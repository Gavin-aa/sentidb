# M1「结果即制品」执行规划

- 依据：`docs/superpowers/decisions.md` 的 **D-01 全节**（`docs/superpowers/decisions.md:17-131`）、
  `docs/superpowers/discussion/2026-11-10-cli-surface-survey.md`（§B.2 互喂矩阵、§E.4、§H.2）、
  `docs/superpowers/decisions.md:381`（按模块索引 M1 = D-01 本体 · T-01 · N-06 · N-11）
- 现状基线：`py -3.11 -m pytest --collect-only -q` ⇒ **3886 条已收集**（3 deselected），
  规划里凡说"测试不该红"的地方都以这一条为基线。
- 本文**不含实现代码**，只给签名、伪代码、行号区段。

## 0. 三条口径（先钉死，后面每条都按它写）

1. **"行"的身份只有一个**：`(kind, src_id)`。任何命令的"一片东西"都是这种行；合成列
   （`score` / `hop` / `event_id` / `subject_kind` / `subject_id`）挂在这一行上，不是另一种形状。
2. **`--into` 写的就是这条命令这次返回的那批行**，不多不少：
   - `mm-events` / `mm-timeline` 的 `--limit` 只是显示裁剪（`mmcmd/events.py:196-197`、
     `:229-230` 的 help 原文写着"`--json` 不受它裁剪"）⇒ `--into` 写**全部**；
   - `mm-relational` 的 `--limit/--offset` 是分页（`cli.py:3642` 的切片就是"本页"）⇒ `--into`
     写**本页**，manifest 里记 `limit/offset/total`。
   两种都是"命令返回的那批行"，只是各命令早就声明了"返回"是什么。
3. **不碰**：`querylang`、三个存储引擎、`optimizer`、`index`、`app.db`、`schema.json`
   （`docs/superpowers/decisions.md:66-71`）。唯一允许动的库侧接口是 `MultiModelStore`
   的**读面加一个可选参数**（§3.2 的 `vector_top_k(..., keys=)`）；图的"多起点"**留在命令层**
   （§3.1），不动 `graph_layers`。

---

## 1. 文件级改动清单

### 1.1 新增

| 文件 | 职责（一句话） |
|---|---|
| `src/sentidb/result.py` | `Result` 的唯一读写口：名字闸 / 原子写 / manifest（复用 `repro` 的三段构造器）/ 五种内部行形状的互转 / 合成列登记表 |
| `src/sentidb/mmcmd/rekey.py` | T-01 换身份算子 `mm-rekey`：把一片 X 的键集投影成一片 Y 的键集（一条 `register()` + 一个 handler，按 `mmcmd/__init__.py:38-49` 的约定注册） |
| `tests/test_result.py` | 制品层自己的判据（落盘形状、名字闸、原子性、head 校验、`mm-repro --check` 互通） |
| `tests/test_mm_rekey.py` | 换身份算子的判据（正向投影、去重、via 列不存在、主码不中、`--into` 回灌） |
| `tests/test_mm_relational_from.py` | `--from` 行源与 `--among` 键集约束的判据（也可以并进 `test_cli.py`，见 §5.2） |
| `tests/test_m1_acceptance.py` | D-01 三条验收的可执行形态（§5.3） |

### 1.2 修改（按文件，给现有行号区段）

**`src/sentidb/cli.py`**（当前 8387 行；下面行号是本轮实测，与调研文档里的旧行号有整体偏移，以本表为准）

| 行号区段 | 改什么 |
|---|---|
| `3` | 模块 docstring 的"五十二个子命令" → 加 `mm-rekey` 后改数（`tests/test_cli.py:2578-2581` 会数它） |
| `2188-2264` `_cmd_mm_hybrid` | 尾部（`2256-2258` 打印结果那段）加 `--into`：把 `rows` 写成制品 |
| `3575-3673` `_relational_execute` | **两条**接缝：`3630` 的 `records, readings = _relational_fetch(...)` 换成"取行源"（`--from` 走这里）；`3665` 渲染之前加 `--into` 写盘 |
| `3339-3411` `_relational_fetch` | 不动；新增一个并列的 `_result_records(store, result, kinds)`（同形状 `[{"kind","src_id","values"}]`） |
| `3816-3945` `_cmd_mm_relational` | 入口加 `--from` / `--among` / `--among-via` / `--into` 的**互斥与合法性**判断（放在 `3855-3862` 之后、`3864` 之前） |
| `3968-4041` `_cmd_mm_vector` | `4025-4032` 写死的四列投影 → `--select`；`4016-4017` 的 `vector_top_k(...)` 加 `keys=`（`--from` 时传键集）；`--into` 写在 `4039` 返回前 |
| `4087-4168` `_cmd_mm_graph` | `4118-4138` 的"恰好给一个"三元化（`--seed` / `--path` / `--from`）；`4142-4155` 分层渲染加 `src_id` 列并支持多起点（`--from`）；`--into` |
| `3727-3767` `_run_hybrid_statement` | 混合语句那条路的 `--into`（与 `_cmd_mm_hybrid` 同一句） |
| `6606-7970` `_build_parser` | 六段 `add_argument`（§2.2）；`6610` 的 epilog 补 `mm-rekey`；`6714-6715` 之后无需动（`register_all` 已覆盖新模块） |
| `7972-8051` `_check_args` | 加 `--into` / `--from` 的跨参数校验（例如 `--from` 与 `--workspace` 互斥） |

**`src/sentidb/mmcmd/aggregate.py`**（1693 行）

| 行号区段 | 改什么 |
|---|---|
| `171-220` `register` | 加 `--from` / `--into` / `--where` 三个参数 |
| `981-1008` `_fold` | 第一个形参 `store` → `source`（行源迭代器）；`1006-1007` 的 `for kind in kinds: store.fold(...)` 搬进新的 `_store_source()` |
| `858-870` `_Group` | 组键从"裸 tuple"补一个**列名**视图：`dim.spec` 与 `key` 的对应在写制品时用（`_Group` 本身不改字段） |
| `1091-1108` `_reading_of` | 加 `source` 一格（`"store"` / `"result"` ），打印与 `--json` 都要 |
| `1327-1365` `_cmd_mm_agg` | 选行源、`--where` 过滤、`--into` 写盘 |
| `1606-1655` `_render_footer` | 加一行"这批行从哪来"（`--from` 时）；其余不动 |

**`src/sentidb/mmcmd/events.py`**（963 行）

| 行号区段 | 改什么 |
|---|---|
| `154-233` `register` | 两条命令各加 `--from` / `--into` |
| `239-251` `_Candidate` | 加一个 `row: dict` 字段（`_collect` 的 `375` 行手里已经有整行，白拿） |
| `367-399` `_collect` | `389-391` 建 `_Candidate` 时把 `row` 带进去；`--from` 时改走"结果行 → 候选" |
| `465-509` `_similarity_components` | `event_id`：从"组内最小下标"（`469` 那句 docstring + `root`）换成**成员键集摘要** |
| `512-519` `_event_views` | 排序键 `view.event_id` 从 int 变 str，仍确定（`sorted(groups)` 同理） |
| `703-820` `_cmd_mm_events` | `--into`：把成员摊平成行（`+event_id`）写盘；**打印形状不动** |
| `848-945` `_cmd_mm_timeline` | `--into`：明细行（不受 `--limit` 裁剪）写盘 |

**`src/sentidb/mmcmd/exports.py`**（1206 行）

| 行号区段 | 改什么 |
|---|---|
| `171-173` `SYNTHETIC_COLUMNS` | 改成从 `result.SYNTHETIC` 导入（值扩到五个），不在这里维护第二份 |
| `182-212` `ExportRequest` | 加 `result: str \| None = None`；`205-212` 的 `source` 属性加一支 `"result"` |
| `229-267` `resolve_columns` | `256-259` 那条"`score` 只有 `--from-query` 有"放开到 `source in ("query","result")`；`--from` 时列集以**制品 manifest 的 `columns`** 为准 |
| `292-323` `read_rows` | 加第四支 `_read_result(...)`，返回同样的 `(rows, funnel)` |
| `394-418` `_read_ids` | 不动（`--from` 的缺失语义照抄它的 `--allow-missing`） |
| `906-907` `_source_count` | 三选一 → 四选一 |
| `910-943` `_request_of` | 消息里加 `--from`；**保住"恰好给一个"这个子串**（`tests/test_mm_export.py:1102` 咬它） |
| `959-997` `_summary_lines` | `969-983` 的 if/elif 加 `"result"` 一支（漏斗四层） |
| `1000-1120` `_cmd_mm_export` | `--bundle data`（N-06）在写盘那一步分叉 |
| `1142-1206` `register` | 加 `--from` / `--bundle` |

**`src/sentidb/mmcmd/repro.py`**（1233 行）

| 行号区段 | 改什么 |
|---|---|
| `104` `STUDY_SCHEMA` / `106` `MANIFEST_SUFFIX` | 不动（**制品 manifest 沿用这两个常量**，不造第二个格式）；若嫌跨模块引私有名，见 §2.1 附注 |
| `322-345` / `348-385` / `396-406` / `559-582` | 不动（`result.py` 直接调用这四个构造器，`_state_readout` / `_embedding_facts` / `_method_of` / `_result_readout`） |

**`src/sentidb/multimodel.py`**（7980 行）

| 行号区段 | 改什么 |
|---|---|
| `6451-6502` `vector_top_k` | 加一个可选 `keys: set \| None = None`（`6486` 的循环里一句 `if keys is not None and key not in keys: continue`）——让"在给定键集里打分"复用同一份打分与排序，不在 handler 里写第二份余弦 |
| `6173-6208` `graph_layers` | **不动**（多起点在命令层做：每个起点一次 BFS，按最小跳合并，见 §3.1） |

**`src/sentidb/webpages/query.py`**（2062 行）

| 行号区段 | 改什么 |
|---|---|
| `394` `_LAYER_ROW` / `399-406` `_parse_layers` | 正则改成接受第 3 列（`层 src_id token`），token 取第 3 格 |
| `356` `_SCORED_ROW` / `359-374` `_parse_vector_rows` | 表头从 `score kind src_id 摘要` 起，若 `--select` 换了列序要按表头解析（`mm-vector` 的默认列序**不变**，这一处只在用户改 `--select` 时才需要；见 §3.2） |
| 构造 `mm-graph` argv 的那一段 | `--from` → `--seed` |

---

## 2. 接口签名

### 2.1 `Result` 的落盘格式

**目录布局**（D-01 的 `<store>/.results/`）：

```
<store>/.results/
    <NAME>.jsonl                 # 数据：一行一个 JSON 对象（flat，与 mm-export 的数据文件同形）
    <NAME>.jsonl.manifest.json   # 出处：sentidb.study/1 + 两段扩展
```

> ⚠️ **与 D-01 原文的一处修正**：D-01 写的是 `<NAME>.manifest.json`（`docs/superpowers/decisions.md:29`）。
> 但 `mmcmd/repro.py:1004-1006` 的 `_manifest_path()` 把档名钉成 `<产出物全名> + ".manifest.json"`。
> 选 `"<NAME>.jsonl.manifest.json"` 的收益是**白拿一样东西**：`mm-repro --check .results/<NAME>.jsonl`
> 立刻可用（`_load_manifest` 只校验四段是 dict，`1122-1151`，多出来的顶层键不报错），
> 于是"这份结果是在第几版上算的"不是我自己编的字段，而是项目已有的核对命令。
> 代价：文件名比 D-01 多 5 个字符。**建议按后者，并在 D-01 上加一行注。**

**一行长什么样**（flat，键序即列序）：

```
{"kind": "answer", "src_id": "1001", "author_id": "…", "created_at": 1741…,
 "event_id": "9f2a1b8c0d3e"}
```

- `kind` / `src_id` **恒在**（与 `mmcmd/exports.py:162` 的 `KIND_COLUMN` 同一条规矩）；
- 其余键 = 声明列（`store.columns_of(kind)` 的子集）+ 合成列；
- 不写 `null` 之外的"缺键"：键不存在 ≠ 值是 null（`mmcmd/exports.py:497-498` 的原则照搬）。

**manifest**（`sentidb.study/1` + 两段）：

```jsonc
{
  "schema": "sentidb.study/1",
  "created_at": "2026-11-14 10:22 +08:00",
  "store":  { "store_id": …, "head": 12, "state_tag": …, "state_digest": …, "kinds": {…} },   // repro 原样
  "code":   { "version": …, "commit": …, "dirty": … },                                        // repro 原样
  "method": { "command": "mm-agg", "statement": null, "argv": {…},
              "embedding": {…}, "print": {"score_digits": 4} },                               // repro 原样
  "result": { "n_rows": 37, "columns": ["kind","src_id",…], "digest": …,
              "digest_algo": "sha256/rows/1", "sample": […] },                                // repro 原样
  "rows":   { "origin": "rows",            // "rows" | "groups" | "keys"
              "columns":     ["author_id", "created_at", "body_text"],
              "synthetic":   ["event_id"],
              "limit": 0, "offset": 0, "total": 412 },     // 分页类命令才填
  "chain":  { "from": "ev",                // 上一步的制品名（没有就是 null）
              "from_digest": "…",          // 上一步 manifest 的 result.digest
              "head": 12 }                 // 与 store.head 冗余存一份，便于 --from 直接报两个数
}
```

- `rows.origin` 是**读侧唯一要判的东西**（§2.3）：
  `rows` = 库里真实实体行；`groups` = 派生行（组表，`kind="group"`）；`keys` = 纯键行（换身份产物）。
- `chain.head` 与 `store.head` 必须相等，写盘时由同一份 `state` 取，**不各算一次**。

**函数签名**（`src/sentidb/result.py`）：

```python
SYNTHETIC: tuple[str, ...] = ("score", "hop", "event_id", "subject_kind", "subject_id")
ORIGINS: tuple[str, ...] = ("rows", "groups", "keys")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")   # 不许 / \ .. 开头点

def results_dir(store) -> Path
def list_results(store) -> tuple[str, ...]                 # 名字排序；目录不在 ⇒ ()
def write_result(store, *, name: str, origin: str, rows: list[dict],
                 columns: tuple[str, ...], synthetic: tuple[str, ...],
                 argv: dict, statement: str | None = None,
                 limit: int = 0, offset: int = 0, total: int = 0,
                 force: bool = False) -> Path
def read_result(store, name: str) -> "Result"              # 见下：五道闸
def to_records(result, *, kinds=None) -> list[dict]         # → [{"kind","src_id","values":{…}}]
def to_pairs(result, *, kinds=None) -> list[tuple]         # → [(key, row)]，**key 不一定是 EntityKey**
def from_records(records, *, columns) -> list[dict]        # cli 形状 → flat 行
def cell(record, column: str) -> object                    # 取值口：先 values，再 kind/src_id

@dataclass(frozen=True)
class GroupKey:
    """派生组的"键"：`kind="group"`、`has_vector=False`、`src_id="g:…"`。

    ⚠️ **不能是 `EntityKey`**：`identity._coerce_kind` 对不认识的 kind **当场报错**
    （`identity.py:109-122`，模块文档第 18 行"不认识的 kind 当场报错，不兜底"），
    所以 `EntityKey("group", …)` 会抛 `ValueError` —— 这是本节最容易踩的一颗雷。
    `_Fold.step`（`aggregate.py:928-978`）只用 `key.kind` / `key.has_vector` / `key in dict`
    三样，`GroupKey` 够了。
    """
    kind: str = "group"
    src_id: str = ""
    has_vector: bool = False

@dataclass(frozen=True)
class Result:
    name: str
    origin: str
    rows: list[dict]
    columns: tuple[str, ...]
    synthetic: tuple[str, ...]
    manifest: dict
    @property
    def keys(self) -> tuple                     # ((kind, src_id), …)，保持行序
    @property
    def kinds(self) -> tuple[str, ...]          # 制品里真的出现过的 kind（含 "group"）
```

`write_result` 的六步（伪代码）：

```
1  name 过 NAME_RE，不过 ⇒ UsageError(3)，消息列出已有的名字
2  results_dir(store).mkdir(exist_ok=True)
3  目标两个文件任一已存在且 not force ⇒ 3（列出是哪几个；与 mm-snapshot 的"不静默覆盖"同一取向）
4  序列化 jsonl → 写 <name>.jsonl.tmp-<pid> → os.replace          # 失败不留半成品
5  manifest = {"schema": STUDY_SCHEMA, "created_at": cli._fmt_time(now), "store": state,
              "code": code, "method": method, "result": result, "rows": …, "chain": …}
   其中 state/method/result 三段**调 repro 的四个构造器**（lazy import，避循环：
   repro 在模块级 import cli，而 cli 会在 handler 里 import result）
6  同样先 tmp 再 replace（manifest 最后落 ⇒ 见到 manifest 就意味着 jsonl 已完整）
```

`read_result` 的五道闸（每道都必须是**响的**，不许静默）：

| # | 闸 | 不过时 |
|---|---|---|
| 1 | 名字合法 + 文件存在 | 3，消息列出 `list_results(store)` |
| 2 | `manifest["schema"] == "sentidb.study/1"` | 5（`cli.UnsupportedFormat`，与 `mmcmd/repro.py:1116-1121` 同一档） |
| 3 | `manifest["store"]["head"] == store.head` | 3，消息给两个数 + "上一步是在第 N 版算的，库已到 M 版；重跑上一步，或加 `--allow-stale` 认下这批行" |
| 4 | `columns` 里每一列要么是某个 kind 的声明列、要么在 `synthetic` 里 | 5，消息列出"这一列既不在 schema 里、也不在合成列里" |
| 5 | `origin` ∈ `ORIGINS` | 5 |

**附注（私有名）**：`result.py` 会用到 `repro._state_readout` / `_embedding_facts` / `_method_of` /
`_result_readout` 四个下划线函数。仓库自己对"跨模块引私有名"是有意见的
（`mmcmd/aggregate.py:42-45`），但也已有先例（`cli.py:2873`、`cli.py:3618`）。两条路：
① 照现状引用，并在 `result.py` 顶部写一行理由（"manifest 只能有一份实现"）；
② 把这四个改名成公开名并留 `_x = x` 别名——**只有一个测试会受影响**，
`tests/test_mm_repro.py:422` 咬的是 `_code_identity`，它不在改名清单里。建议 ①，把 ② 留给下一轮。

### 2.2 八条算子新增参数的准确写法

先定名（**这是本节最重要的一条，见 §9 异议一**）：

| 参数 | 语义 | 谁有 |
|---|---|---|
| `--into NAME` | 把这次返回的那批行写成一个制品 | 8 条算子全部 |
| `--from NAME` | **把制品换成一个行源**（= 这批行就是待处理的全部行），不是"加一个过滤条件" | `mm-relational` / `mm-vector` / `mm-graph` / `mm-agg` / `mm-events` / `mm-timeline` / `mm-export` |
| `--seed TOKEN` | **`mm-graph` 的起点**（原 `--from TOKEN` 改名让位） | 只有 `mm-graph` |
| `--among NAME [--among-via COL]` | **键集约束**（行仍从库里按 `--kind` 取，只保留 `--among-via` 那一列的值落在键集里的行） | `mm-relational`（M1 只做这一条；`mm-graph --among` 属 M4，`docs/superpowers/decisions.md:359` 早已定了它的形状） |

> 为什么 `--among` 必须与 `--from` 分开：D-01 的验收第 1、2 条都要走**反向**一步
> （"这 5 个人写的东西"= 用一片 `user` 的键去筛 `answer`），而 `--from` 的语义是"换成行源"，
> 拿 `user` 的行当 `answer` 的行源在字面上就不成立。`--among` 是 `IN (键集)`，不是行源。

`argparse` 定义（**`--from` 的 `dest` 必须显式写成 `from_result`**：`from` 是 Python 关键字，
`args.from` 是语法错误，只有 `getattr(args, "from")` 能读——这类细节写错一次要查半小时）：

```python
# ── mm-relational：cli.py:7795-7798（--workspace 之后、set_defaults 之前）
p_relational.add_argument("--into", default=None, metavar="NAME",
                          help="把这批行写成一个制品（<store>/.results/<NAME>.jsonl）")
p_relational.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                          help="把一份制品换成**行源**：这批行就是全部待处理的行"
                               "（不是加一个过滤条件；与 --workspace 互斥）")
p_relational.add_argument("--among", default=None, metavar="NAME",
                          help="键集约束：只保留 `--among-via` 那一列的值落在该制品键集里的行")
p_relational.add_argument("--among-via", dest="among_via", default=None, metavar="列",
                          help="哪一列去对键集（缺省 = 本命令的主码 src_id）")
```

```python
# ── mm-vector：cli.py:7834-7838
p_vector.add_argument("--select", action="append", default=None, metavar="列[, 列…]",
                      help="投影（缺省仍是 score/kind/src_id/摘要，所以默认输出逐字节不变）")
p_vector.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                      help="只在制品这批行的向量里排名（不再是全库 top-k）")
p_vector.add_argument("--into", default=None, metavar="NAME")
```

```python
# ── mm-graph：cli.py:7865-7868（--from 换成 --seed，再加三个）
p_graph.add_argument("--seed", dest="from_token", default=None, metavar="TOKEN",
                     help="分层模式的起点（**url_token**；旧写法 `--from TOKEN` 已让位给制品名）")
p_graph.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                     help="多起点：制品的每个键都当起点，输出每点的**最小**跳数")
p_graph.add_argument("--into", default=None, metavar="NAME")
```

```python
# ── mm-agg：mmcmd/aggregate.py:197-220
p.add_argument("--from", dest="from_result", default=None, metavar="NAME",
               help="把一份制品换成行源（分组与度量都作用在它上面）")
p.add_argument("--into", default=None, metavar="NAME")
p.add_argument("--where", default=None, metavar="谓词",
               help="先过滤再分组（`predicate.parse` 全集；列名写 kind.列 或唯一的裸列名）")
```

```python
# ── mm-events / mm-timeline：mmcmd/events.py:175-200 / 215-233
p.add_argument("--from", dest="from_result", default=None, metavar="NAME")
p.add_argument("--into", default=None, metavar="NAME")
```

```python
# ── mm-export：mmcmd/exports.py:1171-1173 旁边
parser.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                    help="第四来源：一份制品（`--kind` / `--from-query` / `--from-ids` 之外的第四个，"
                         "四选一）")
parser.add_argument("--bundle", choices=("full", "data"), default="full",
                    help="full = 三件套（缺省，逐字节同今天）；data = 只写数据文件（N-06）")
```

**handler 入口**（每条的插入点，照抄即可）：

| 命令 | 在哪读参数 | 在哪换行源 |
|---|---|---|
| `mm-relational` | `cli.py:3855` 之后（`_statement_source` 之后、`_relational_kinds` 之前）：`--from`/`--among`/`--into` 三者两两互斥的判定 + `--among` 必须有 `--among-via` 或撞主码 | `cli.py:3630` 那一行：`records, readings = _source_of(store, args, options)` |
| `mm-vector` | `cli.py:3996`（`--similar/--vector` 二选一）之后 | `cli.py:4016-4017`：`hits, total = store.vector_top_k(..., keys=keyset)` |
| `mm-graph` | `cli.py:4118`（"恰好给一个"）扩成"三者恰好一个" | `cli.py:4142`：`--seed` 走今天那条；`--from` 走 `_multi_seed_layers` |
| `mm-agg` | `mmcmd/aggregate.py:1330-1334`（`top`/`dims`/`measures` 解析之后） | `aggregate.py:1345` 的 `_fold(store, …)` → `_fold(source, …)` |
| `mm-events` | `mmcmd/events.py:706-708` | `events.py:714` 的 `_collect(store, kinds)` → 有 `--from` 时 `_candidates_from(result, store)` |
| `mm-timeline` | `mmcmd/events.py:851-855` | 同上（`events.py:858`） |
| `mm-export` | `mmcmd/exports.py:1007`（`_request_of`） | `exports.py:292-323` 的 `read_rows` 加第四支 |

`--into` 的写入点一律**排在渲染之前、取数之后**（渲染可能被 `--json` 短路，而写盘不该被短路）：
`cli.py:3664`（relational）、`cli.py:4038`（vector）、`cli.py:4154`（graph）、
`aggregate.py:1356`、`events.py:733`、`events.py:864`、`cli.py:2258`（hybrid）。

### 2.3 `--from` 接的是"键集"还是"整片结果"

**选"整片结果"，但只信它三样东西：键、合成列、manifest。**

| 方案 | 差别 | 判 |
|---|---|---|
| A 只接键集（`kind<TAB>src_id`，调研 §H.1） | 下游拿不到 `score`/`hop`/`event_id`，也拿不到列；`mm-agg --from` 只能"限制到这些键"，做不到"在这些键上按任意列分组"——`aggregate.py:1006-1007` 的折叠拿不到"一片行" | **否**。调研自己判过它"不闭合"（survey §H.1 末段"它不闭合，原因说清楚" + §H.2 末段"`mm-agg` 的输出不进这个上类型"那一段） |
| B 接整片结果 | 行、列、合成列、manifest、口径全在 | **是** |

但"整片结果"里**哪些字段是权威**，必须再切一刀，否则会出现第二份真值：

- **权威**：行的**身份与顺序**（`(kind, src_id)` 序列）、**合成列的值**（`score`/`hop`/`event_id`
  —— 库里没有它们，只有制品有）、`manifest.store.head`、`rows.origin`、`rows.columns`/`synthetic`；
- **不作权威（但也不回库重读）**：声明列的值就是制品里那一份。理由：制品是**那一刻的快照**
  （`head` 已钉住），回库重读等于把"结果"变成"再算一次"，而 D-01 买的第一样东西正是"中间物
  有名字、有版本坐标、能 diff"（`docs/superpowers/decisions.md:86`）。

于是 `--from` 的实现是**一条**流水线，六条命令共用：

```
read_result(store, name) → Result
  ↓ to_pairs(result, kinds=…)            # flat 行 → (key, row)；key 是 EntityKey 或 GroupKey
  ↓ [命令自己的取数/过滤/排序/分页]
  ↓ [--into 时] from_records(...) → write_result(...)
```

**`origin` 决定这份制品能喂给谁**（这条表要写进 `read_result` 的错误消息里）：

| origin | key 是什么 | 能喂 | 喂不进时说什么 |
|---|---|---|---|
| `rows` | 真的 `EntityKey`（`identity.py:139-190` 归一：bigint→int、hex→str） | 全部七条 | — |
| `keys` | 真的 `EntityKey`（`mm-rekey` 的产物，`src_id` 是**已解析的主码**） | 全部七条 | — |
| `groups` | `GroupKey`（不是库里的实体） | **只有 `mm-agg` 与 `mm-export`** | 3：「这份结果是分组表（`origin=groups`），它的行是"某一组"，不是库里的实体 —— 喂不进图/向量/换身份/事件；要取行请先 `mm-relational --from top --select …` 换成行」 |

两条例外（`--from` 时**必须**回库取，因为制品里存不下）：

1. **向量**（`mm-events` / `mm-timeline` / `mm-vector --from`）：`store.get_vector(key)`
   （`multimodel.py:5834`），并且**head 必须相等**才允许（§2.1 的第三道闸）——
   "向量在 head 之后被换过"就是假读数的源头，宁可退 3。
2. **`--kind` 的列契约**（`mm-agg --where` / `mm-export --columns`）：列的合法性按
   `store.columns_of(kind)` 判，不从制品偷。

### 2.4 与 `--from-ids` / `--from-query` 的关系

**并存，不合并，`--from` 是第四个来源。**

| 已有 | 它接什么 | M1 之后怎么活 |
|---|---|---|
| `--from-query FILE`（`exports.py:1171`） | 一条语句（`.mmq`），**重跑一次查询** | 不动。它给的是"当时那名次"的**重放**，`--from` 给的是"某一次的**快照**"——两者语义不同（一个要模型可再跑，一个不碰模型） |
| `--from-ids FILE`（`exports.py:1173`） | 人手写的一列编号（`exports.py:891-903`） | 不动，但**在 help 里降级**成"手抄号的老路"；`--from` 是它的上位形态（有键、有顺序、有位次分、有 manifest） |
| `--from NAME`（新） | 一份制品 | 第四来源，`_source_count` 从 3 变 4（`exports.py:906-907`） |

**不合并的理由**（三条，都要写进 `--from` 的 help，否则下一个人一定会问"为什么不干脆吃掉 `--from-ids`"）：
① `--from-ids` 允许 `--allow-missing` 的"少几条也交付"，而 `--from` 的制品自带 `n_rows`，
少一条就对不上账——把它们合并会让"交付一份少了 3 条的数据集"变成合法动作；
② `--from-ids` 的 id 是**人手写的**，`--from` 的 id 是**命令写的**，前者要容忍拼错（`_lookup_id`
的"`类型/编号` 与裸编号两套写法"），后者不该容忍；
③ `--from-query` 要 `--embedding`（`exports.py:1204`），`--from` 一个模型都不需要。

`mm-export` 与 `mm-repro` 的边界也不变：`mm-export` 出制品，`mm-repro --check` 核对制品，
`--from` 只影响"取数的来源"，不影响交付三件套的形状（`exports.py:34-39`）。

### 2.5 `--into` 的写盘纪律（四条）

1. **读命令 + `--into` = 自己声明要写盘。** `mm-agg` / `mm-events` / `mm-timeline` 都用
   `recover="report"`（`aggregate.py:1336`、`events.py:708`、`events.py:855`）打开库，一个字节
   都不写库目录 —— 而 `--into` 会往 `<store>/.results/` 写两个文件。这是**口径变更**，
   必须同时改三处 docstring（`aggregate.py:186`、`events.py:169`、`events.py:209` 的"只读"那句），
   否则文档在说谎。`tests/test_mm_events.py:427` 的 `_library_shape` 断言同理：它不传 `--into`
   所以不会红，但**判据的注释要写明"这是不给 `--into` 时的读数"**。
2. **`.results/` 不在提交点里**：`multimodel.py` 的 `_tracked_names()` 是一张固定的名字表
   （行段/向量段/版本账/`commits.log`），`.results/` 一个都不命中 ⇒ 不进 `commit.json`、
   不进 `verify()` 的缺口、不被 `mm-compact` 当孤儿尾巴。**也不会进 `mm-snapshot`**
   （`multimodel.py:3190-3210` 只拷 schema + `_tracked_names()` + 已提交长度）——
   这是"丑但不崩"的一格，见 §7 第 12 条。
3. **原子写**：先写 `<NAME>.jsonl.tmp-<pid>` 再 `os.replace`；manifest **最后**落。
   于是"看得见 manifest"⇒"jsonl 完整"。失败路径 `unlink(missing_ok=True)`，不留 `.tmp`。
4. **不静默覆盖**：目标存在且无 `--force` ⇒ 3（与 `mmcmd/exports.py:44-53`、`mm-snapshot` 同一取向）。

---

## 3. 五处形状降级的具体改法

### 3.1 `mm-graph`（`cli.py:4087-4168`）

**改哪个函数**：`_cmd_mm_graph` 的分层分支（`4142-4155`）+ `_display_token`（`4082-4084`）。

**改成什么**：

- 人读表：`层 | src_id | token`（列序照全仓惯例：身份在前、显示在后 —— 见 `cli.py:4030` 的
  `score kind src_id 摘要`）。
  `4150` 的 `_table(["层", "token"], rows)` → `_table(["层", "src_id", "token"], rows)`；
  `4149` 的 `rows.append([str(hop), _display_token(key, token_map)])` 中间插一格 `str(key.src_id)`。
- 制品行：`{"kind": "user", "src_id": …, "token": …}` + 合成列 `hop`。
  `kind` 今天是常量（`graph_layers` 只走 `user` ↔ `user`，`multimodel.py:6194` 的
  `_as_user_key`），**写进制品、但人读表不单开一列**（一列全是 `user` 的表只是噪声）。
- 多起点（`--from`）：新增 `_multi_seed_layers(store, keys, depth, direction, relation)`：

  ```
  best = {}
  for key in keys:
      for hop in range(depth + 1):
          for node in store.graph_layers(key, hops=depth, …)[hop]:
              best[node] = min(best.get(node, hop), hop)
  ```

  正确性理由：多源 BFS 的距离 = 各源距离的最小值；而 `graph_layers` 的口径是"最短距离**恰好** k"
  （`multimodel.py:6177-6182`），所以逐源取最小之后仍然"一个节点只在一层"。
- 规模闸：`GRAPH_MAX_SEEDS = 500`，超 ⇒ 3 并给数（`|seeds| × BFS` 是乘法，不说清就会有人喂一个 5 万条的制品）。

**兼容风险（谁会挂）**：
- `src/sentidb/webpages/query.py:394-406`：`_LAYER_ROW = ^(\d+)\s+(\S+)\s*$` 锚死两列 ⇒ 三列时
  `_parse_layers` 返回 `[]` ⇒ 图表变成 0 行。**必须同一提交改**成 `^(\d+)\s+(\S+)\s+(\S+)`（token 取第 3 格）。
- `tests/test_web_query.py:1005-1012` 走**真 CLI**（没有 `fake`）⇒ 依赖上面那个解析器；解析器改对了它就绿。
- `tests/test_web_query.py:985-1002`：`--from` → `--seed` 要改两行断言。
- `tests/test_three_models_export.py:235-252` `_graph_rows` / `_layers`：`cells[1]` 从 token 变 src_id
  ⇒ 改成 `cells[2]`（3 处调用点由 helper 自动吃掉）。
- `cli.py:4153` 的 `# 共 N 个节点` 那句话不变（`webpages/query.py:428-433` 靠它取"共 N 个"）。

### 3.2 `mm-vector`（`cli.py:3968-4041`）

**改哪个函数**：`_cmd_mm_vector` 的 `4025-4032`。

**改成什么**：

- 默认投影**逐字节不变**：`score, kind, src_id, 摘要`。`--select` 给了才换列序，
  规则照 `mm-relational` 的 `--select`（`cli.py:3595-3599` 的 `_resolve_column`：
  写 `kind.列` 或唯一的裸列名，歧义 ⇒ 3）。
- `score` 提升为**全局合成列**：`exports.py:171-173` 的 `SYNTHETIC_COLUMNS` 改为从
  `result.SYNTHETIC` 导入（值从 `("kind","score")` 扩到五个）。于是 `mm-export --columns score`
  从"只有 `--from-query` 有"（`exports.py:256-259`）放开到"`--from-query` 或 `--from` 有"。
- `--from`：`store.vector_top_k(..., keys=keyset)`（`multimodel.py:6479` 的 `keys` 参数）。
  读数行要换口径：今天 `# 命中 N 条（-k K；候选 {total} 条活向量；…）`（`cli.py:4034-4035`）
  里的"活向量"在 `--from` 时是**这批行里有向量的条数**，不是全库 —— 另起一句，不改老那句。

**兼容风险**：
- `webpages/query.py:356` 的 `_SCORED_ROW` 锚死"第一个 token 是 `\d+\.\d{4}`" ⇒ 用户
  `--select` 换了列序会解析错。缓解：**默认列序不变**，且 `--select` 时页面本来就不该按固定列序解析 ——
  在 `_parse_vector_rows` 里按表头行（`line.lstrip().startswith("score")`，`365`）取列位；
  这是 12 行以内的改动，做在 §3.1 的同一提交里。
- `tests/test_three_models_export.py:213-228` `_vector_rows` / `_vector_ids`：默认列序不变 ⇒ 不红。

### 3.3 `mm-events`（`mmcmd/events.py:703-820`）

**改哪个函数**：`_similarity_components`（`465-509`）+ `_Candidate`（`239-251`）+ `_cmd_mm_events` 的 `--into`。

**改成什么**：

1. **`event_id` 从"组内最小下标"换成"成员键集摘要"**：
   `event_id = sha256("\n".join(sorted(f"{kind}\t{src_id}" for (kind, src_id) in 成员)))[:12]`
   —— 注意是 `sorted(生成器)` 而不是 `sorted(单个字符串)`（后者会把字符串拆成字符排序，
   出来的仍然"稳定"，但**两个不同的成员集可以撞同一个 id**）。
   性质：同一成员集 ⇒ 同一个 id（跨机器、跨运行、跨"这次只跑了前 5000 条"之外的差异）；
   成员变了 ⇒ id 变了（这是**对**的：它不是一个稳定的"事件编号"，而是"这一组内容"的名字）。
   排序键 `512-519` 的 `view.event_id` 从 int 变 str，仍确定（`sorted()` 对 str 成立）。
2. **成员摊平成行**：`_Candidate` 加 `row: dict`，`_collect` 的 `375` 行手里本来就有整行
   （`for key, row in store.all_rows(kind)`），`389-391` 建候选时顺手带上，零额外 IO。
   `--into` 写：每个成员一行 = 它的声明列 + 合成列 `event_id`；`origin="rows"`。
3. **打印形状不动**（`806-817` 那几行逐字保留）。D-01 说的是"使所有数据形状收敛到
   `(kind, src_id)`"（`docs/superpowers/decisions.md:31`），这件事发生在**制品层**；
   把打印表也摊平会让 `webpages/events_page.py` 与 18 条 `mm-events` 判据一起改，收益为零。

**兼容风险**：
- `--json` 的 `events[].event_id` 从 int 变 str：`webpages/events_page.py` **一个 `event_id` 都没读**
  （已核，全文 0 命中），`tests/test_web_events_page.py:424` 与 `:705` 的夹具里塞的是 int，
  它们只是假 JSON、没有类型断言 ⇒ 不红。
- `tests/test_mm_events.py:204` 自己写着"事件的**可比较签名**……**不含 event_id**" ⇒ 现有判据对 id 无感，
  这正是当初把签名设计成"成员集合"的红利。
- 唯一要改的是文档：`events.py` 的 docstring 里"事件号 = 组内最小下标"那段（`465-478`）与
  模块头（`1-150` 里的 T4 那一条）。

### 3.4 `mm-agg`（`mmcmd/aggregate.py`）

**这是唯一有内部风险的一处**（`docs/superpowers/decisions.md:76`），三件事分开做：

**(a) 组键从裸 tuple 改成"行里的一列"**

- 引擎侧**不改**：`_Group.key` 仍是 `tuple`（`858-870`），它是 `_sorted_groups`（`883-894`）
  与 `_order_key`（`872-880`）的比较载体，动它等于动排序口径。
- 制品侧**投影成列**：写 `--into` 时，一行 = `{dim.spec: value}` + 每个 measure 一个键
  （名字就是 `measure.name`，`_Measure` 在 `733-741` 已有 `name`）。
  `kind` / `src_id` 按 D-01 的"主键契约"（`:59-64`）：
  - **按实体维度分组**（`author_id` → user、`question_id` → question，映射表在 `LABEL_TARGETS`
    `157-162`）：`kind = LABEL_TARGETS[列]`，`src_id = 那一个值`，另加合成列
    `subject_kind` / `subject_id`。**天然可回灌**（它的键就是库里的键）。
  - **按非实体维度分组**（`kind` / `@day` / `@len` / `state`）：`kind = "group"`，
    `src_id = "g:" + sha256(按 dim 顺序拼的组键文本)[:12]`，另加合成列 `group_key`（JSON 文本）。
    `origin = "groups"`。
  - 缺值组（`_Group.missing_dimension`，`867-869`）：组键里那个 `None` 写成 JSON `null`，
    `src_id` 照算（`null` 参与拼接，不特殊处理 —— 特殊处理就是第二套口径）。

**(b) `_fold` 的取数入口换成行源**

```python
def _fold(source, kinds, dims, measures, *, lo, hi, windowed) -> _Fold        # 现在 (store, …)
def _store_source(store, kinds) -> Iterator[tuple]                           # 就是今天 1006-1007 那两句；key 是 EntityKey
def _result_source(result, kinds) -> Iterator[tuple]                         # key 可能是 EntityKey 或 GroupKey
```

`_Fold.step`（`928-978`）**一个字符都不改**（它是纯回调，调研 §H.2 第 3 条已核）。
但 `step` 里有两处依赖"这是库里的行"，`--from` 时必须兜住：

| 位置 | 今天 | `--from` 一份 `origin="groups"` 的制品 |
|---|---|---|
| `944` `if key.has_vector and key in self.vector_keys` | 事件候选口径 | `GroupKey.has_vector=False`（**不是** `EntityKey`：`EntityKey("group", …)` 会抛 `ValueError`，见 §2.1 的 `GroupKey`）⇒ 候选恒 0，**不报错** |
| `946-948` `row.get("author_id")` | 数不同作者 | 制品里没有 `author_id` 就是 `None` ⇒ 分母变小，footer 要说明"这批行里没有 author_id" |
| `aggregate.py:344` `_selected_kinds(store, requested)` | 把 `--kind` 对着 `store.kinds()` 校验 | **`--from` 时必须跳开这一步**：`--kind group` 在库里不存在，会退 3。`kinds` 改从 `result.kinds` 取，`store.kinds()` 只用于 footer 的分母 |

`state.vector_keys = store.vector_live_rows()`（`1005`）在 `--from` 时**照样取**（它只服务候选计数），
但 footer 那行"事件候选"必须写清是"这批行里同时有向量与 created_at 的"——今天这句话已经这么写了
（`1627`），不改。

**(c) `--where`**

- 解析：`predicate.parse`（`predicate.py:426`）+ `cli._where_node`（`cli.py:3012`）的列校验，
  与 `mm-relational` **同一句**（`cli.py:3604-3605`）。
- 执行：**内存过滤**，接在行源之后、`step` 之前（`_where_source(source, node, kinds)`），
  判定复用 `relational.executor._matches`（`executor.py:477`）+ `cli._rewrite_fields`
  （`cli.py:2967`）—— `_relational_fetch` 的 node 归一就是这两句（`cli.py:3364-3375`）。
- 代价要打在输出里：`InSet`/任意谓词都拿不到索引区间（`executor.py:362-380` 只认 `Compare`/`Between`）
  ⇒ `--where` 时读数要写"先全表过一遍谓词再分组（`scanned` = 活行数）"。

**兼容风险（会崩的那一格）**：`_reason_of`（`1141-1157`）里 `kind_columns[kind]`（`1152`）是**直接下标**。
`--from` 一份 `origin="groups"` 的制品时，`kind="group"` 不在 `kind_columns` 里 ⇒ **KeyError**（不是 3，是 traceback）。
两处都要兜：`kind_columns.setdefault(kind, ())`，或者 `contributing` 先过 `kind in kind_columns`。
这是两处"不改就会崩"的第二处（第一处是 §2.1 的 `GroupKey`）。

### 3.5 `mm-export`（`mmcmd/exports.py`）

**改哪个函数**：`read_rows`（`292-323`）+ `_request_of`（`910-943`）+ `_source_count`（`906`）+ `resolve_columns`（`229-267`）。

**改成什么**：

- 第四来源 `_read_result(store, request)`：`read_result` → 行 → 漏斗四层
  `结果 N 条 / 缺失 M 条 / 区过滤 K 条 / limit J 条 / 导出 I 条`。
  缺失语义照 `_read_ids`（`394-418`）：默认一个文件都不写，`--allow-missing` 才放。
- `--from` + `--at` ⇒ 3（照 `926-930` 对 `--from-query` 的那条理由：制品自带 head，再盖一个版本号就是撒谎）。
- `resolve_columns` 的列集：`--from` 时以**制品 manifest 的 `rows.columns`**为准（不重新从
  `store.columns_of` 推），仍然是"未知列 ⇒ 3"（`247-255` 那套判断直接复用）。
- N-06：`--bundle data` 只写 `data` 一个文件（`bundle_names` `756-766` 返回三件套，写盘那一步跳过
  两个），stdout 打一行"这不是交付物：没有变量字典与出处，别人拿到不能核对"。

**兼容风险**：
- `_source_count` 从 3 变 4 ⇒ `--kind --from NAME` 同时给要退 3。**消息必须保留"恰好给一个"子串**
  （`tests/test_mm_export.py:1102`）。
- `_summary_lines`（`959-997`）的 if/elif 是**穷举**：漏加一支 ⇒ `--from` 时打印的是"取数：… 活行"
  那套整表的话（**静默错**，最危险的一类）。判据：`--from` 的 `取数：` 那一行必须以"结果 "开头。
- `SYNTHETIC_COLUMNS` 扩大 ⇒ `resolve_columns` 的 `score` 闸不放开的话，`--from` 导 `score` 会退 3。

---

## 4. 两个必要件

### 4.1 T-01 换身份算子：`mm-rekey`

- **叫什么**：`mm-rekey`（"换的是行的 key"）。不叫 `mm-recast` / `mm-cast`（那会被读成**类型**转换，
  而这里换的是**身份**）；不叫 `mm-reidentify`（太长，且 `identity.py` 已被占名）。
- **放哪**：`src/sentidb/mmcmd/rekey.py`，一个 `register(sub)` + 一个 `_cmd_mm_rekey`，
  按 `mmcmd/__init__.py:38-49` 的约定加进 `MODULES`（注册顺序放在 `aggregate` 之后、`profile` 之前）。
- **签名**：

```python
p = sub.add_parser("mm-rekey", help="换身份：把一片 X 的键集投影成一片 Y 的键集（只读库、只写制品）")
p.add_argument("--store", required=True)
p.add_argument("--app-db", default=None)                     # 鉴权门要它（tests/test_authz.py:178-213）
p.add_argument("--from", dest="from_result", required=True, metavar="NAME")
p.add_argument("--via", required=True, metavar="COL",
               help="源结果里的一列，它的值是目标实体的**主码**（如 answer.author_id）")
p.add_argument("--kind", required=True, metavar="KIND", help="目标实体类型（如 user）")
p.add_argument("--into", default=None, metavar="NAME")
p.add_argument("--allow-missing", action="store_true",
               help="via 值在库里找不到对应实体时照样产出（缺失数记进 manifest）")
p.add_argument("--json", action="store_true")
```

- **返回什么**：

```
Result(origin="keys")
  rows:      [{"kind": "user", "src_id": "<32hex>", "token": "<url_token 或 None>"}]
  columns:   ("token",)          # 只为显示；不改变身份
  synthetic: ()                  # 映射计数若给 --json，放读数里，不做 1:N 的列
  manifest.chain.from = <源制品名>；manifest.chain.from_digest = <源 result.digest>
```

  人读形态 = 一张两列表（`kind | src_id`）+ 三行读数：
  `# 源 412 行 → 去重 37 个 user → 缺失 0 → 写 37 行`。
- **语义边界（必须写进 docstring）**：
  1. **只做正向**（一条内容 → 它的作者）。反向（一个人 → 他写的东西）是 `--among`，不是 `mm-rekey`
     —— 反向是"用键集筛行"，行仍然来自库里（§2.2 的 `--among`）。
  2. `--via` 的值必须是目标 kind 的**主码**；**不做 `url_token` 二次解析**
     （`_resolve_graph_user`（`cli.py:4060-4079`）那种"先主码再线性扫"是为**单值**输入设计的，
     对 412 行会退化成 412 × 12 万次比较）。要 url_token 请先 `mm-relational --select` 换列。
     主码不中 ⇒ 3 并列出前 10 个不中的值（`--allow-missing` 才放）。
  3. 去重但**保序**：输出行的顺序 = 源行里第一次出现的顺序（与 `--from-ids`"按名单顺序"
     （`exports.py:80`）同一格）。
  4. `kind` 不在库里 ⇒ 3（列 `store.kinds()`）。
- **量级**：一个模块 ~250 行 + `cli.py:3` 的计数 + `tests/test_cli.py:2548-2566` 的名字表 + epilog。

### 4.2 N-06 导出「仅数据」

在上面 §3.5 里落了：`--bundle {full,data}`，默认 `full` 逐字节不变。

**为什么不叫 `--no-codebook`**：那样会写出一份 manifest，而它 `files[]` 里的 codebook sha256
（`exports.py:780-781` 的"每个文件都算"）就没有对应文件 —— 一份**自相矛盾**的出处，比没有出处更坏。
`--bundle data` 的代价如实登记：**这份文件不能 `mm-repro --check`**（没有 manifest），
所以 help 与 stdout 各说一次。

### 4.3 N-11 出处页列

**结论：N-11 不能放进 M1 的主体，原因是它撞 D-01 自己的"不碰 schema.json"（`docs/superpowers/decisions.md:70`）。**

拆开看它其实是两件事：

| 一半 | 现状 | 能不能在 M1 做 |
|---|---|---|
| **读/导出这一半** | 只要库里**有**那一列，`mm-export` 与 `--into` 会自动带出去（`resolve_columns` 走 `store.columns_of`，`exports.py:242-245`）；今天 `content` 上没有"出处页"列，所以导不出 | 不需要改代码。**零工作量** |
| **写这一半** | 采集侧不记"这一条是从哪个页（问题第 1 页 / 话题页）抓到的"。关系库里唯一同类的列是 `user.found_via`（`src/sentidb/relational/loader.py:165/183/197/406`，取值如 `"comment_parent"`），**内容三张表上都没有这个列** | **不能**：要么加列（= 动 `schema.json` + `mm-import` 的装载映射 + 真库迁移），要么改采集脚本。两者都在 M6/M7 |

**建议**：把 N-11 从 M1 的模块索引那一行（`docs/superpowers/decisions.md:381`）摘出去，挂到
M7（治理）或与 T-24（扩库任务）一起做；M1 里只留一句备注："结果/导出带得动任何已声明的列，
所以 N-11 的落地形态不需要 M1 再动一行代码"。**如果坚持要在 M1 落**，最小形态是：
给 `answer`/`article`/`pin` 各加一列 `found_via`（名字与 `user` 那一列对齐，不新造词），
`mm-import` 的装载映射里置 `None`，采集侧逐步填；迁移 = `schema.json` 变更是**追加列**，
`mm-verify` 不查列集，老库读这一列会拿到 `None` ⇒ **不需要迁移脚本**，但需要
①`docs/superpowers/decisions.md:70` 那条"不碰 schema.json"加一行例外、②一个 `mm-agg --by found_via`
的判据证明"这一列真的读得出来、全是 null 时 `_reason_of`（`aggregate.py:1141-1157`）说的是
『这一列在这类行上全空』而不是 0"。这仍然是**半个功能**（数据是空的），所以我不建议。

---

## 5. 测试与验收

### 5.1 现有用例里会因为这次改动而**必须改判据**的（逐条，可扫）

| 文件:行 | 用例 | 为什么红 | 怎么改 |
|---|---|---|---|
| `tests/test_cli.py:2548-2566` | 命令名全集（`names` 集合） | 新增 `mm-rekey` ⇒ 集合不等 | 加一个名字（那一行有注释惯例，照写） |
| `tests/test_cli.py:2578-2581` | docstring 里的"五十二个子命令" | 计数不等 | 改 `cli.py:3` 与这里的期望值 |
| `tests/test_cli.py:2584-2585` | epilog 里每条子命令都要露脸 | 同上 | `cli.py:6610` 的 epilog 加 `mm-rekey` |
| `tests/test_web_query.py:985-1002` | `test_graph_params_reach_the_cli` | `--from` → `--seed` | 两行断言 |
| `tests/test_three_models_export.py:235-252` | `_graph_rows` / `_layers` | 第 2 格变 `src_id` | `cells[1]` → `cells[2]` |
| `tests/test_web_query.py:1005-1012` | `test_graph_no_out_edges_is_a_legal_result` | 走真 CLI + 页面解析器 | **不用改**，只要 `webpages/query.py:394` 跟着改 |
| `tests/test_mm_repro.py:746` | manifest 顶层键**恰好**是六个 | 只在 `mm-repro` 自己的 `--stamp` 上成立 | **不用改**：制品的 manifest 由 `result.py` 写，`repro.py:1069-1074` 一个字不动 |
| `tests/test_mm_events.py:427-452` | E-5 只读（库目录文件集合不变） | 只在 **给 `--into`** 时才变 | **不用改判据**，改注释（§2.5 第 1 条） |
| `tests/test_mm_export.py:1096-1102` | "来源恰好一个" | 消息要加 `--from` | 保住"恰好给一个"子串 ⇒ **不用改** |
| `tests/test_mm_agg.py:653-658` | 同库同参两次逐字节相同 | `--from` 时 manifest 的 `created_at` 会变（制品里不该比这个） | 该用例不传 `--into` ⇒ 不红；新用例只比 `jsonl` 字节，不比 manifest |

**扫不出、但必须顺手核的**（脚本给不出，只能读）：
`src/sentidb/webpages/analysis.py` 读 `mm-agg --json`、`webpages/events_page.py` 读 `--json`。
两者都按**键**取，不按位置 ⇒ `--json` 加键（`source` / `origin`）属于加性变更，安全；
但 `analysis.py:833` 与 `events_page.py:444/531` 的 argv 构造**不要**跟着改（页面不提供 `--into`/`--from`，M1 不给页面开这两个口）。

### 5.2 新增测试

| 文件 | 用例（名字即判据） |
|---|---|
| `tests/test_result.py` | `test_a_result_round_trips_with_the_same_bytes`（同输入两次 `--into` ⇒ jsonl 逐字节相同）<br>`test_a_bad_name_is_a_usage_error_and_lists_what_exists`<br>`test_an_existing_name_is_refused_without_force`（3，且目标文件零改动）<br>`test_the_manifest_is_a_study_1_and_repro_check_says_identical`（`mm-repro --check` ⇒ 0）<br>`test_a_result_from_another_head_is_refused_with_both_numbers`（head 12 vs 13 ⇒ 3，消息含两个数）<br>`test_a_column_that_is_neither_declared_nor_synthetic_is_unsupported`（5）<br>`test_a_failed_write_leaves_no_tmp_file`（模拟中途异常 ⇒ 目录里只有旧文件） |
| `tests/test_mm_rekey.py` | `test_contents_become_their_authors`（answer 412 行 → 37 个 user）<br>`test_the_order_is_first_appearance_not_the_set_order`<br>`test_a_via_column_that_does_not_exist_lists_the_ones_that_do`（3）<br>`test_an_id_that_is_not_in_the_library_is_refused_unless_allow_missing`（3 / 0）<br>`test_the_output_can_be_fed_to_mm_graph`（制品 origin=keys 能被 graph 吃）<br>`test_a_url_token_is_not_silently_resolved`（这一条是"不猜"的守卫） |
| `tests/test_mm_relational_from.py`（或并入 `test_cli.py`） | `test_from_replaces_the_row_source_not_the_filter`（同一份制品 + `--where` ⇒ 先换源再筛）<br>`test_from_with_workspace_is_refused`（3）<br>`test_among_keeps_only_rows_whose_column_hits_the_keyset`（`--among people --among-via author_id`）<br>`test_among_on_an_empty_keyset_returns_zero_rows_not_everything`（`predicate.InSet` 的空集语义，`predicate.py:402-407`） |
| `tests/test_mm_agg.py`（追加） | `test_folding_a_result_equals_folding_the_store`（同一批行，两条路的每组数字相等 —— `--from` 的正确性锚）<br>`test_where_filters_before_grouping_and_the_denominator_says_so`<br>`test_a_group_row_is_a_row`（`kind="group"` + `src_id="g:…"` + `group_key`）<br>`test_an_entity_group_carries_subject_kind_and_subject_id`<br>`test_group_rows_do_not_crash_the_reason_of_missing_columns`（§3.4 的 KeyError 守卫） |
| `tests/test_mm_events.py`（追加） | `test_event_id_is_a_digest_of_the_member_keys`（改一个成员 ⇒ id 变；同一集 ⇒ 两次相同）<br>`test_into_writes_one_row_per_member` |
| `tests/test_mm_export.py`（追加） | `test_the_fourth_source_is_a_result_and_says_so_in_the_funnel`<br>`test_bundle_data_writes_one_file_and_says_it_is_not_a_deliverable`<br>`test_from_and_at_together_is_a_usage_error` |
| `tests/test_web_query.py`（追加） | `test_a_three_column_layer_table_still_parses`（解析器对列数不敏感） |

### 5.3 D-01 三条验收 → 可执行脚本

放在 `tests/test_m1_acceptance.py`，三条各一个用例，全部走**真的 CLI**（`main(argv)`）与
真的库（照 `tests/test_mm_agg.py:156-172` 的 `env` 夹具造：`loader.create_multimodel_store` +
`HashingEmbedding(dim=4)` + `appdb.bootstrap_admin`）。

**A-1 事件 → 参与者 → 他们写的东西**

```
mm-events   --store S --app-db A --similarity 0.9 --into ev
mm-rekey    --store S --app-db A --from ev --via author_id --kind user --into people
mm-relational --store S --app-db A --kind answer --among people --among-via author_id \
              --select src_id,author_id --into theirs
mm-export   --store S --app-db A --from theirs --out OUT
```

断言（每条都要能红）：
1. 四步全 `rc == 0`；
2. `ev.jsonl` 每一行都有 `event_id`，且 `{"kind","src_id"}` 无重复；
3. `people.jsonl` 的键集 == `{author_id of ev 的行}`（**集合相等，方向双向都断**）；
4. `theirs.jsonl` 每一行的 `author_id` 都在 `people` 里，且 == "全库 answer 里 author_id ∈ people"（**与手算对拍**）；
5. 五个 manifest 的 `store.head` **全是同一个数**（第 5 个是 `mm-export` 的 `store.head`，`exports.py:785/792`）。

**A-2 分组能回灌**

```
mm-agg      --store S --app-db A --by author_id --measure count --into top
mm-relational --store S --app-db A --from top --order=-count --limit 5 --into five
mm-relational --store S --app-db A --kind answer --among five --among-via author_id --into theirs2
```

断言：
1. `top.jsonl` 的行 = 组数，每行有 `count` 与 `subject_kind/subject_id`（实体维度分组 ⇒ `origin="rows"`，
   `kind="user"`，**天然可回灌**：这是 D-01 主键契约那一节的原话）；
2. `five.jsonl` 恰好 5 行，且是 `count` 降序（tie-break = `src_id`，`mm-relational` 的
   `_relational_sort_rows` 已有强制 tie-break，`cli.py:3414-3432`）；
3. 第三步的 0 行不是错：如果那 5 个人一条 answer 都没有，`rc == 0` 且 `# … 匹配 0 条`。
   **反例守卫**：给 `--among` 一个空制品 ⇒ 0 行，**不是全表**（`predicate.InSet` 的空集语义）。

**A-3 交付一致（任意中间结果 → export）**

```
for each producer in (mm-agg, mm-events, mm-graph, mm-vector, mm-relational, mm-rekey):
    producer … --into probe_<name>
    mm-export --store S --app-db A --from probe_<name> --out OUT_<name>
```

断言：
1. 6 次 `mm-export` 全 `rc == 0`；导出的数据行数 == 制品的 `result.n_rows`；
2. 导出的 manifest 的 `store.head` == 制品 manifest 的 `store.head`（**这是 D-01 那句话的
   可执行形态**：`docs/superpowers/decisions.md:92`）；
3. `mm-repro --check <store>/.results/probe_<name>.jsonl` ⇒ 0（"相同"）——
   §2.1 的文件名修正就是为了这一条能跑；
4. 反例守卫：把制品里的一列**改成 schema 里没有的名字**再 `--from` ⇒ 5，且不写任何文件。

---

## 6. 迁移

**不用迁。**

| 问题 | 答案 | 依据 |
|---|---|---|
| 老库（`_scratch/` 下那些）要不要迁 | **不要** | `Result` 只新增 `<store>/.results/` 一个目录，第一次 `--into` 时 `mkdir(exist_ok=True)` 建；老库一个字节不变 |
| `schema.json` 要不要动 | **不要** | D-01 明写不碰（`docs/superpowers/decisions.md:70`）；`rows.columns` 只是 schema 的**子集投影**，不新增声明列 |
| 提交点/`commit.json` 要不要动 | **不要** | `.results/` 不在 `_tracked_names()` 里（`multimodel.py` 那张固定名字表）⇒ 不进提交点、不被 `mm-verify` 当缺口、不被 `mm-compact` 当孤儿尾巴 |
| `app.db` 要不要动 | **不要** | 制品不写审计（与 `mm-export` / `mm-snapshot` 同一档，`exports.py:115-120`）。**这一条要写进 `--into` 的 help**，否则下一个人会问"为什么我导了 37 次审计里一条都没有" |
| 快照要不要带 `.results` | **不带，且要写进 `mm-snapshot` 的 docstring** | `multimodel.py:3190-3210` 只拷 schema + 已提交名字集。结论：**快照是一份库，不是一份研究**；要带走研究，连 `.results/` 一起拷 |
| `_scratch/` 下的老库能不能直接 `--from` | 能，只要它的 `head` 与制品一致；不一致 ⇒ 3（§2.1 第三道闸） | 同一条闸，不需要额外迁移 |

**唯一一处"看起来像迁移"的事**：如果采用 §2.1 的文件名修正，D-01 的原文（`:29`）要加一行注。
那是**文档**改动，不是数据迁移。

---

## 7. 风险清单（会崩 → 只是丑）

| # | 等级 | 风险 | 谁受伤 | 拦法 |
|---|---|---|---|---|
| 1 | **会崩（ValueError）** | 用 `EntityKey("group", …)` 去表示派生组 ⇒ `identity._coerce_kind` 当场抛（`identity.py:109-122`，那条"不认识的 kind 当场报错，不兜底"是**故意的**） | 第一次 `--from` 一份分组表 | §2.1 的 `GroupKey`（duck-typed：只要 `.kind` / `.has_vector` / 可哈希）+ §3.4 的 `_selected_kinds` 绕行 |
| 2 | **会崩（traceback）** | `mm-agg --from` 一份 `origin="groups"` 的制品 ⇒ `_reason_of` 的 `kind_columns[kind]` KeyError（`aggregate.py:1152`） | 任何人把分组表喂回 agg | §3.4 的两处兜底 + `test_group_rows_do_not_crash_the_reason_of_missing_columns` |
| 3 | **会崩** | `--from` 的 `dest` 写成 `from` ⇒ `args.from` 语法错误，import 期就炸 | 整个 CLI | §2.2 的 `dest="from_result"`，八处一致（7 条 + `mm-rekey`） |
| 4 | **静默错（最坏）** | `mm-export --from` 走了 `kinds` 分支 ⇒ 导出**全表**而 manifest 说"来自制品" | 交付物 | `_source_count`/`source` 属性/`_summary_lines` 三处同一提交；判据断"`取数：` 那一行以『结果 』开头" |
| 5 | **静默错** | `--from` 时 `head` 不等仍读旧向量的制品（`mm-events --from` 的向量回库取） | 事件聚类结果 | §2.1 第三道闸（默认 3），`--allow-stale` 才放，且 manifest 记 `stale: true` |
| 6 | **会崩（别人）** | `mm-graph` 加列 ⇒ `webpages/query.py:394` 解析出 0 行（页面空表，不报错） | 网页「图」页 | 同提交改解析器 + `tests/test_web_query.py:1005` 这条真 CLI 判据 |
| 7 | **会崩（别人）** | `mm-graph --from` → `--seed` ⇒ 网页 argv 构造与 1 条判据 | 网页「图」页 | 同提交改 `webpages/query.py` 的 argv + `test_graph_params_reach_the_cli` |
| 8 | 慢 | `mm-graph --from` 的 `|seeds| × BFS` 乘积 | 有人喂 5 万条制品 | `GRAPH_MAX_SEEDS = 500` ⇒ 3 并给数 |
| 9 | 慢 | `mm-agg --where` / `--among` 拿不到索引区间 ⇒ 全表扫 | 大库上的日常分析 | 读数里如实打 `scanned`（`cli.py:3409` 的口径），并在 footer 说一句 |
| 10 | 丑 | `event_id` 从 `1` 变 `3f2a1b8c9d0e` ⇒ 人读输出里的"事件 1"变成一串 hex | 人 | 接受（D-01 明写要换，`docs/superpowers/decisions.md:55`）；判据已声明"签名不含 event_id"（`tests/test_mm_events.py:204`） |
| 11 | 丑 | `mm-agg` 的非实体分组行 `kind="group"`，一个库里不存在的 kind 出现在制品里 | 读制品的人 | `origin="groups"` + §2.3 那张"能喂给谁"的表 |
| 12 | 丑 | `.results/` 在库目录里，`ls` 会多一个目录；快照不带它 | 人 | §6 那条 docstring |
| 13 | 丑 | `--into` 时读命令会写盘 ⇒ 三处 docstring 的"只读"要加限定语 | 读文档的人 | §2.5 第 1 条 |

**"有没有哪一处会让 3400+ 条测试大面积失败"——没有。** 理由：
① 本计划不碰 `_table()`（`cli.py:439`）、不碰 `ExecResult`/`HybridResult`（`multimodel.py:1140`）、
不碰 `columns_of`/`read_at`/`fold` 的契约，而 3886 条里绝大多数是靠这三样不动的；
② 唯一"改形状"的两处（graph 的列、events 的 id）都已核对过受影响的判据各 ≤ 3 处；
③ 新增命令 `mm-rekey` 只触发"命令全集"这一类**登记型**判据（`tests/test_cli.py`、`tests/test_authz.py`），
后者是按 `_mm_names()` 自动算的（`tests/test_authz.py:185-213`），只要挂 `--store` + `--app-db` 就不用改。
真正的风险不是"大面积红"，而是**第 4/5 条那种"全绿但答案错"**。

---

## 8. 分五次提交

每个提交都要能**独立跑绿**（`py -3.11 -m pytest -q`），且能不回滚就上线。

| # | 名字 | 改什么 | 做完能验什么 | 预估 |
|---|---|---|---|---|
| **C1** | `feat(result): 制品层 + mm-relational --into` | `result.py`（新）；`mm-relational` 的 `--into`（`cli.py:3664`）；`exports.py:171-173` 合成列收口；`tests/test_result.py`。**不动任何命令的输出** | ① 任意关系查询能落成制品；② `mm-repro --check` 对制品说"相同"；③ 名字闸/覆盖闸/原子性/`head` 闸四条各自能红；④ 3886 条全绿（这一提交**不改形状**，所以它是"基线没动"的证据） | ~500 行 |
| **C2** | `feat(result): --from 行源 + --among 键集 + export 第四来源` | `--from`（relational / vector / export）；`--among` / `--among-via`；`mm-vector --select`；`mm-query`/`mm-hybrid` 的 `--into`；`vector_top_k(keys=)`；`tests/test_mm_relational_from.py` + `test_mm_export.py` 追加 | 验收 **A-3**（任意结果 → export）与 **A-2 的前两步**；`--from` 与 `--workspace` 互斥、`--from --at` 互斥、空键集 0 行 | ~600 行 |
| **C3** | `feat(mm-rekey): T-01 换身份算子` | `mmcmd/rekey.py`（新）+ `mmcmd/__init__.py:38-49` 加一行 + `cli.py:3` 计数 + `cli.py:6610` epilog + `tests/test_cli.py:2548-2566` + `tests/test_mm_rekey.py` | 验收 **A-1 的前两步**（事件 → 参与者）；"不猜"的三条（via 列不存在 / 主码不中 / url_token 不静默解析） | ~300 行 |
| **C4** | `refactor(mm-graph): --seed 改名 + 两列 + 多起点`；`feat(mm-vector): --from/--into` | `cli.py:4087-4168`、`:7806-7877`、`webpages/query.py:394-406`、`tests/test_web_query.py:985-1002`、`tests/test_three_models_export.py:235-252` | 网页「图」页与「相似」页**仍然工作**（这是本提交唯一的验收重点：形状改了、界面没坏）；`mm-graph --from` 的多起点最小跳口径 | ~250 行 |
| **C5** | `feat(mm-events,mm-agg): id 摘要 + 行源折叠 + --where` | `events.py`（`event_id`、`_Candidate.row`、`--into`）；`aggregate.py`（`_fold` 行源、`--where`、组键成列、`--into`）；`--bundle data`（N-06）；`tests/test_m1_acceptance.py` | 验收 **A-1 全条** + **A-2 全条**；`test_folding_a_result_equals_folding_the_store`（折叠口径不变）；`--bundle data` 只出一个文件 | ~700 行 |

**为什么把 agg 与 events 放最后**：它们是唯一"改内部取数入口"与"改 id 语义"的两处，
而前四个提交已经把制品层、行源、换身份都验过了 —— 一旦 C5 出问题，二分就在 C5 内部，
不用回看 C1–C4。

**不建议合并 C1+C2**：C1 的价值恰恰是"**没有改任何输出**"的那份证据。合并之后，
"3886 条全绿"就同时证明了四件事，等于什么都没证明。

---

## 9. 对 D-01 的两条异议

**异议一：`--from` 这个名字与 `mm-graph --from` 撞了，而且 D-01 把两件不同的事都叫 `--from`。**

- 事实：`cli.py:7865` 今天 `p_graph.add_argument("--from", dest="from_token")` —— `--from` 是
  **BFS 起点**。D-01 让 `--from` 变成"行源"（`:30`），于是同一个 flag 在九条命令里两个意思。
  这不是可以靠文档解决的重名：`mm-graph --from top5` 在今天会退 1（"总库里没有 user/top5"），
  用户看到的是一句**看起来对**的话。
- 另一件事：D-01 说"8 条算子各加两个参数"（`:30`），但验收第 1、2 条都要走**反向**一步
  （用一片 `user` 的键去筛 `answer`），而反向不是"行源"而是"键集约束"。两者共用一个名字，
  下一个人一定会把它实现成"过滤"（=`--from` 变成 `WHERE id IN …`），而那就退回方案 A 了。
- 建议：`--from` 只保留"行源"一个意思；`mm-graph` 的起点改名 `--seed`（3 个文件、1 条判据）；
  新增 `--among [--among-via]` 承担"键集约束"。**`--among` 不是新词**：
  `docs/superpowers/decisions.md:359` 已经为 `mm-graph --among <ids>` 定过形状。
- 代价：D-01 要加一行注（不是新决定）。

**异议二：N-11 并进 M1 是错配。**

- 事实：`docs/superpowers/decisions.md:381` 把 N-11 挂在 M1（"结果即制品"）下，
  而 N-11 的缺口在**采集侧不写这一列**（§4.3），补它必须动 `schema.json` + 装载映射 ——
  正是 D-01 自己列的"明确不做"（`:70`）。
- 后果：如果照模块索引做，M1 会为了一个"导出菜单的第二项"去违反自己的边界条款，
  而且做出来仍是半功能（列在、值全空）。
- 建议：N-11 移到 M7（与 T-24 扩库任务一起），M1 只记一句"导出/制品能带任何已声明列，
  所以 N-11 的落地不需要 M1 改代码"。

**对 D-01 其余部分没有异议**，包括最贵的两条：每一步落盘的手感代价（`:78`）与
"买不到 SQL 一样灵活"（`:80-86`）——这两条在实现上都已经是最省的那条路
（复用 `repro` 的 manifest、复用 `exports` 的列契约、复用 `predicate` 的谓词）。

---

## 附：本规划里"听到但没核"的清单（下一个人从这里开始）

| # | 待确认 | 读哪 |
|---|---|---|
| 1 | `predicate.InSet` 在 `executor` 里是否真的只走内存（我按 `_pushdown_of_part` 只认 `Compare`/`Between` 推的） | `src/sentidb/relational/executor.py:362-460`、`predicate.py:401-423` |
| 2 | `_relational_render` 会不会因为 `options["json"]` 与 `--into` 同时给而短路写盘 | `cli.py:3492-3536`、`3665-3673` |
| 3 | `mm-timeline --into` 的"全部明细"在大库上的内存（`_collect` 已经把候选全物化了，所以不是新增代价） | `mmcmd/events.py:367-399` 已读，结论：不新增 |
| 4 | `verify()` 是否会把 `.results/` 下的文件当"孤儿" | `multimodel.py` 的 `_tracked_names()` 与 `verify()`（`6726`）——**已核 `_tracked_names()` 是固定名字表，不命中**；`verify()` 的缺口判定没逐行读 |

**已在规划过程中查实、不再需要确认的**（写在这里免得下一个人重查）：
`EntityKey` 不接受 `"group"`（`identity.py:109-122`）⇒ 必须有 `GroupKey`；
`vector_top_k` 没有键集参数（`multimodel.py:6451-6502`）⇒ 加一个可选 `keys=`；
`fold()` 是纯流式、无 kind 白名单（`multimodel.py:2413-2465`）；
`mm-repro` 的 manifest 顶层键被一条判据钉死为六个（`tests/test_mm_repro.py:746`）⇒ 制品的 manifest 不走 `_stamp`。
