# mm-import：批量建库（--from-raw / --from-jsonl）。spec: docs/superpowers/specs/migration/01-import.md

"""`mm-import`：批量建库（`--from-raw` 知乎录制 / `--from-jsonl` 自定义 schema）。

spec：`docs/superpowers/specs/migration/01-import.md`（§5 行契约 / §6 判据 I-1..I-8）
与 `docs/superpowers/specs/migration/README.md` §3（全局契约）。

## 它取代的是什么

在这之前，"把一堆抓下来的录制建成一个库"只有一条路：写一个临时脚本
（`scripts/make_mm_demo.py` 里那三十行就是它的现成版本）。**这里不是新逻辑**——
顺序与那个脚本逐条相同：`create_multimodel_store()` 建库 → `load_all_multimodel()` 装载
→ 读读数。判据 I-2 用**逐列对拍**钉住"这里没有第二份装载逻辑"（同一个 `raw_dir`，
本命令建出来的库与直接 `import loader` 调出来的库逐列相等）。

## 四个承重的形状（每一条都对应一条判据）

1. **唯一建库入口**：`loader.create_multimodel_store()`。模型名（`schema.json` 的
   `embedding.name`）与向量文本列（`vector_text`）**只在这一刻**能写进去
   （`create()` 对已建过的库当场报错）⇒ `--embedding` 必须在建库时定下来，
   事后再想改只能重建（判据 I-8 钉"盘上记的是 `HashingEmbedding`，不是空"）。
2. **唯一装载入口**：`--from-raw` 一律调 `loader.load_all_multimodel()`——取数、
   正文取舍（`pick_body`）、外键补行（`_mm_placeholder`）、向量现算、封存全在它里面。
   `--from-jsonl` 的输入**不是**平台响应（是自己那批行），映射只能在这里做，
   但写盘仍走引擎的批入口 `put_many()`——**没有第三个提交点**。
3. **目录先行检查**：`--store` 必须**不存在或为空**。已存在且非空 ⇒ **3**，
   且**一个字节都不动它**（判据 I-3：库的 `head`、文件集合、内容全不变）。
   静默往里灌的后果是"半新半旧的库"：它打得开、查得到，只是缺了一大半——
   这是最坏的一种结果，因为它看上去是好的。
4. **失败不留半个库**：库目录一旦建出来，**任何**一步抛错都把它删掉再退
   （spec §3.6 / 判据 I-4：目录**不存在**，不是"存在但空"）。例外只有一种：
   `Busy`（目录锁被别人攥着）——那时这份目录不是"我们建到一半的"，删它等于毁别人的活。

## 退出码（spec §4）

| 情况 | 码 |
|---|---|
| 建成 | 0 |
| `--store` 非空 / 指向文件、`--from-raw` 不是目录、`--from-jsonl` 不是文件、JSONL 某行不合契约（多键 / 缺必填列 / 坏 JSON / 身份重复） | 3 |
| 建库或装载中途失败（磁盘错、引擎报错、语义模型装不起来） | 1（半成品已删） |
| 目录锁被占 | 2 |
| 库结构版本不认识 | 5 |

⚠️ **`--from-raw` 指错目录落 3，不是 1**（`01-import.md` §4 的表格；与 README §3.2 那句
"raw 目录不存在 ⇒ 1"不一致——本命令按**分册**走：那是"你给错了输入"，重试无用）。
真正的**数据层**失败（装载中途炸、磁盘满）才落 1。

## `--from-jsonl` 的行契约（spec §5，逐字实现）

每行一个 JSON 对象；**保留键** `kind`（必须是这个库声明过的实体）与 `src_id`（身份），
其余键**即列**：

* 多出来的键 ⇒ **3** 并点名（**不许静默丢**：丢掉之后"按那一列查不到"看起来像它没有
  那个属性；也**不许隐式扩 schema**：`schema.json` 只能在 `create()` 那一刻定）；
* 缺列 ⇒ 按那一列的**可空性**走：可空填空（`None`），**不可空 ⇒ 3 并点名**。
  可空性的唯一一份声明是 `sentidb.relational.schema.TABLES` 里的 DDL（多模型库这边
  只记列名、不记 `NOT NULL`），而它记的列与 `loader.MM_SCHEMA` 逐列对应——两处都有
  道理的只有那一份；
* 一行坏 ⇒ **整批中止**并报行号（不是"跳过这一行"）：半批数据比没有数据更难查
  （"为什么这条在、那条不在"）。要在解析前中止 ⇒ 建库之前就把整份文件读完；
* 同一个 `(kind, src_id)` 出现两次 ⇒ **3** 并点名两行。引擎的 `put` 对该情形是
  "换掉"（保留最后一条），在本命令里那就是**静默丢掉前一条**——不许。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from sentidb import cli
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import PK_COLUMN, PutOp, RowOp
from sentidb.relational import loader
from sentidb.relational import schema as relational_schema
from sentidb.storage.segment_kind import Busy

#: `--embedding` 的两档。`hash` 是默认（`HashingEmbedding(dim=cli.HASH_DIM)`，零依赖）；
#: `semantic` 走**既有那条慢路径**（`cli.build_embedding("bge")` = `BgeEmbedding`，
#: 要 sentence-transformers 与权重）。两个名字记进 `schema.json` 的分别是
#: `HashingEmbedding` / `BgeEmbedding`——`mm-corpus-*` 与 `_mm_corpus_embedding` 认得的就是这两个。
EMBEDDING_CHOICES: tuple[str, ...] = ("hash", "bge", "semantic")
#: ⚠️ `bge` 与 `semantic` 是**同一个模型**的两个名字，这里两个都收：
#: `cli.py` 里其它带 `--embedding` 的命令（`mm-vector` / `mm-query` / …）都用 `bge`，
#: 而本命令先落地时用了 `semantic`。同一件事两个拼法最容易让用户以为有第三种选择，
#: 所以**两个都认**，而输出与盘上记的永远是类名 `BgeEmbedding`（不出现这两个词）。

#: 保留键（不是列）。只有这两个：`kind` 决定投影到哪张表，`src_id` 是身份。
RESERVED_KEYS: tuple[str, str] = ("kind", "src_id")

#: 六种实体行数的**表名与顺序**。**从 `loader.MM_ROW_TABLES` 取**，不在这里另抄一份
#: （那份清单自己就是"表名 → kind"的真值；抄一份的后果与 `table_counts` 那次一样：
#: 加一张表时只改对一处，读数里就少一种实体而没有任何东西报错）。
ROW_TABLES: tuple[str, ...] = tuple(loader.MM_ROW_TABLES)

#: `--json` 的**固定**键集（判据 I-7 断的就是"整份可解析 + 键集合固定"：
#: 两种来源、成功路径上的键一模一样，脚本才敢按字段取值）。
JSON_KEYS: tuple[str, ...] = (
    "store", "source", "input", "embedding", "dim", "rows", "follows", "contents",
    "head", "next_seq", "vector_rows", "vector_live", "sealed", "seal_entries",
    "elapsed_s",
)


def register(sub) -> None:
    """注册 `mm-import`（spec `01-import.md` §2 的语法，一字不差）。"""
    parser = sub.add_parser(
        "mm-import",
        help="批量建库：--from-raw 知乎录制 / --from-jsonl 自定义行（建库前目录必须不存在或为空）",
        description="把一批数据建成一个**新的**多模型库。两种输入二选一：\n"
                    "\n"
                    "  `--from-raw RAWDIR`：知乎录制目录（`<id>__<任务>_p<页>.json`），\n"
                    "  装载走 `loader.load_all_multimodel()`（与直接调它逐列相同）。\n"
                    "  `--from-jsonl FILE`：每行一个 JSON 对象，保留键 `kind` + `src_id`，\n"
                    "  其余键即列、必须全部已在 schema 里声明过。\n"
                    "\n"
                    "`--store` 必须**不存在或为空**：本命令只建新库，不往里灌（非空 ⇒ 3，\n"
                    "且目录一个字节都不动）。建库与装载中途失败 ⇒ 半成品目录被删掉再退\n"
                    "（那比留一个缺了一大半、却打得开的库安全）。\n"
                    "\n"
                    "`--embedding` **在建库那一刻定死**（模型名写进 `schema.json`，之后没有\n"
                    "第二个合法写入时机）：`hash` = `HashingEmbedding(dim=512)`，零依赖；\n"
                    "`semantic` = 既有的 `BgeEmbedding`（要 sentence-transformers 与\n"
                    "`BAAI/bge-small-zh-v1.5` 权重，第一次会下载；装不起来 ⇒ 1）。\n"
                    "\n"
                    "输出：六种实体行数 / 边数 / 向量行数 / `head` / 耗时；`--json` 给同一批\n"
                    "读数的结构化版本（键集合固定，两种来源一致）。",
        epilog="例：\n"
               "  mm-import --store data/mm_new --from-raw data/crawl/raw --seal\n"
               "  mm-import --store data/mm_jsonl --from-jsonl my.jsonl --json\n"
               "\n"
               "JSONL 的一行（`kind`/`src_id` 是保留键，其余是列）：\n"
               "  {\"kind\": \"answer\", \"src_id\": \"1000002183\", \"author_id\": \"3616f8…\",\n"
               "   \"question_id\": 367987556, \"body_text\": \"第一行\\n第二行\", …}\n"
               "  · 多出来的键 ⇒ 3 并点名（不许静默丢、也不许隐式扩 schema）；\n"
               "  · 缺不可空的列 ⇒ 3 并点名；缺可空的列 ⇒ 填空（null）；\n"
               "  · 一行坏 ⇒ 整批中止并报行号（半批数据比没有数据更难查）。\n"
               "\n"
               "退出码：0 建成 / 3 输入或用法不合规（消息逐条点名）/ 1 建库或装载中途失败\n"
               "（半成品已删）/ 2 目录锁被占 / 5 库结构版本不认识。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", required=True, metavar="DIR",
                        help="要建的库目录（**必须不存在或为空**；非空 ⇒ 3 且一个字节都不动它）")
    parser.add_argument("--app-db", default=None, metavar="PATH", help=cli._APP_DB_HELP)
    parser.add_argument("--from-raw", default=None, metavar="RAWDIR",
                        help="知乎录制目录（装载器按 `*__<任务>_p<页>.json` 找文件）")
    parser.add_argument("--from-jsonl", default=None, metavar="FILE",
                        help="JSONL 文件（每行一个对象；保留键 kind + src_id，其余键即列）")
    parser.add_argument("--embedding", choices=EMBEDDING_CHOICES, default="hash",
                        help="建库用的向量模型（缺省 hash = HashingEmbedding(512)，零依赖；"
                             "bge（别名 semantic）= BgeEmbedding，要 sentence-transformers 与权重）。"
                             "**建库那一刻定死**，事后改不了")
    parser.add_argument("--seal", action="store_true",
                        help="装完顺手封边段（`seal_graph()`，读路径从扫边段换成 CSR）。"
                             "默认**不封**：封不封是读性能的取舍，让你显式选"
                             "（JSONL 只有实体行、没有边，那时没有东西可封）")
    parser.add_argument("--json", action="store_true",
                        help="给机器读的读数（整份是一个 JSON 对象，键集合固定）")
    parser.set_defaults(handler=_cmd_mm_import)


# ============================================================================
# handler
# ============================================================================


def _cmd_mm_import(args: argparse.Namespace) -> int:
    """`mm-import` 的全部行为（顺序见模块 docstring 的四条形状）。"""
    source, input_path = _source_of(args)
    target = Path(args.store).expanduser()
    existed = _require_empty_target(target)
    model = _model_of(args.embedding)
    # JSONL 在**建库之前**整份读完：一行坏 ⇒ 连目录都不建（比"建完再删"少一次写盘）。
    # `--from-raw` 的输入校验就是上面那一次 `is_dir()`（文件内容是装载器的事）。
    lines = _parse_jsonl(input_path) if source == "jsonl" else None

    started = time.perf_counter()
    store = None
    try:
        store = loader.create_multimodel_store(target, embedding=model)
        if source == "raw":
            counts = loader.load_all_multimodel(store, input_path,
                                                embedding=model, seal=args.seal)
            sealed = int(counts.get("seal_entries", 0))
        else:
            counts, sealed = _import_jsonl(store, lines, model, seal=args.seal,
                                          path=input_path)
        if not any(int(counts[table]) for table in ROW_TABLES):
            raise cli.UsageError(
                f"{input_path} 里一条实体都没装进去（六种实体全是 0 行），库目录没有留下："
                f"要么输入指错了，要么里面没有任何装载器认得的记录"
                f"（`--from-raw` 只认 `<id>__<任务>_p<页>.json` 这类文件名；"
                f"`--from-jsonl` 每行必须是一个实体）。请确认路径后重来")
        readings = _readings(store, counts, source=source, input_path=input_path,
                             model=model, sealed=args.seal, seal_entries=sealed,
                             elapsed=time.perf_counter() - started)
    except BaseException as exc:
        _close_quietly(store)
        if isinstance(exc, Busy):
            # 目录锁被别人攥着 ⇒ 这份目录里可能有**别人**正在建的库：一份都不删。
            raise
        _discard(target, existed=existed)
        raise
    _close_quietly(store)

    if args.json:
        # `--json` ⇒ **只有** JSON（不混表格、不混说明行）：`json.loads(stdout)` 必须整体
        # 成功，那是脚本唯一的用法（与 `mm-stats` 同一条）。
        print(json.dumps(readings, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")))
        return cli.EXIT_OK
    _print_readings(readings, counts)
    return cli.EXIT_OK


# ============================================================================
# 输入：三种拒绝各有各的话（spec §7 的三关：用户能分清"我写错了"与"数据不在了"）
# ============================================================================


def _source_of(args: argparse.Namespace) -> tuple[str, Path]:
    """`--from-raw` / `--from-jsonl` 二选一 ⇒ `(source, 绝对化过的路径)`。"""
    raw, jsonl = args.from_raw, args.from_jsonl
    if raw is not None and jsonl is not None:
        raise cli.UsageError(
            f"`--from-raw` 与 `--from-jsonl` 是**互斥**的（收到 --from-raw={raw} 与 "
            f"--from-jsonl={jsonl}）：一次建库只认一种输入——知乎录制走 `--from-raw`，"
            f"自己那批 JSON 走 `--from-jsonl`")
    if raw is None and jsonl is None:
        raise cli.UsageError(
            "没有输入：要么 `--from-raw RAWDIR`（知乎录制目录），要么 `--from-jsonl FILE`"
            "（每行一个 JSON 对象，保留键 kind + src_id）。两个都不给就没有东西可装")
    if raw is not None:
        path = Path(raw).expanduser()
        if not path.is_dir():
            raise cli.UsageError(
                f"`--from-raw` 不是一个存在的目录：{raw} —— 装载器按文件名后缀找文件"
                f"（`*__answer_detail_p0.json` / `*__answers_p0.json` / `*__profile_p0.json` "
                f"等），路径打错会让它一条都找不到、建出一个 0 行的空库")
        return "raw", path
    path = Path(jsonl).expanduser()
    if not path.is_file():
        raise cli.UsageError(
            f"`--from-jsonl` 不是一个存在的文件：{jsonl} —— 它要是一个**文件**"
            f"（每行一个 JSON 对象）。目录请用 `--from-raw`")
    return "jsonl", path


def _require_empty_target(path: Path) -> bool:
    """`--store` 必须不存在或为空。返回"目录进来时就已经在"（失败清理要用这个）。

    **只读**：`iterdir()` 一次，不建目录、不写锁、不碰任何文件（判据 I-3 钉的是
    "库的 `head` 与文件集合不变"，这里连 `.lock` 都不许留下）。
    """
    if path.exists() and not path.is_dir():
        raise cli.UsageError(
            f"`--store` 指向的是一个**文件**：{path} —— 它要指向一个要么**不存在**、"
            f"要么**是空目录**的路径（这个文件一个字节都没动）")
    if path.is_dir():
        entries = sorted(child.name for child in path.iterdir())
        if entries:
            shown = "、".join(entries[:5]) + ("…" if len(entries) > 5 else "")
            raise cli.UsageError(
                f"{path} 里已经有东西了（{len(entries)} 项：{shown}）；要重建请换一个目录"
                f"（或自己先删）——本命令**只建新库**、绝不往里灌：半新半旧的库能打开、"
                f"能查，只是缺了一大半，那是最坏的一种结果。"
                f"（这个目录一个字节都没动）")
        return True
    return False


def _model_of(kind: str) -> object:
    """`--embedding` → 一个 Embedding 实例（**建库前**就要定下来，见模块 docstring 第 1 条）。

    `hash` 从 `cli.HASH_DIM` 取维度（**不在本模块另写一个 512**：CLI 其它命令与
    `scripts/make_mm_demo.py` 用的都是那一个常量，抄一份就会有一天建出一个别的维度的库，
    而所有读命令都按 512 维算查询向量）。
    """
    if kind == "hash":
        return HashingEmbedding(dim=cli.HASH_DIM)
    # `bge` 与 `semantic` 同义（`EMBEDDING_CHOICES` 那段说了为什么两个名字都收）：
    # 都走既有那条慢路径（`cli.build_embedding("bge")`）。
    try:
        return cli.build_embedding("bge")
    except ImportError as exc:
        raise RuntimeError(
            f"`--embedding bge`（别名 `semantic`）要 sentence-transformers 与 "
            f"`BAAI/bge-small-zh-v1.5` 权重，这台机器上装不起来（{exc}）。"
            f"要建库请用 `--embedding hash`（零依赖，维度取 cli.HASH_DIM），"
            f"或者先装依赖：`pip install -e \".[embed]\"`（没有权重时它仍会失败）"
        ) from exc


def _parse_jsonl(path: Path) -> list[tuple[int, dict]]:
    """整份读完并逐行解析（**只做语法**：`kind`/列集合要等库建好才知道）。

    空行（含只有空白的行）跳过：JSONL 的通行约定，且它不承载任何数据。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise cli.UsageError(
            f"{path} 不是 UTF-8 文本（{exc}）：JSONL 每行必须是一个 UTF-8 的 JSON 对象"
        ) from exc
    lines: list[tuple[int, dict]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise cli.UsageError(
                f"{path}:{lineno} 这一行不是合法 JSON（第 {exc.colno} 列：{exc.msg}）——"
                f"整批中止，**一行都没有写**（半批数据比没有数据更难查）") from exc
        if not isinstance(payload, dict):
            raise cli.UsageError(
                f"{path}:{lineno} 是一个 {type(payload).__name__}，不是 JSON 对象"
                f"（每行必须是 `{{…}}`）——整批中止，一行都没有写")
        lines.append((lineno, payload))
    return lines


# ============================================================================
# 装载：raw 走载入器，jsonl 走引擎的批入口（**没有第三个提交点**）
# ============================================================================


def _import_jsonl(store, lines: list[tuple[int, dict]], model, *, seal: bool,
                  path: Path) -> tuple[dict[str, int], int]:
    """把 JSONL 的行装进 `store`，返回 `(七张表口径的行数, 封存条目数)`。

    与 `load_all_multimodel` 的关系：**输入不是平台响应**，所以"`kind`/`src_id` → 一行"
    这一段只能在这里做；但落盘只有一处——`store.put_many(entities)`，一次提交
    （与载入器"实体一批、边一批"同一个批入口、同一条提交语义）。JSONL 的行契约里
    **没有边**，所以这里不产生 `put_edge`。
    """
    kinds = tuple(store.kinds())
    columns = {kind: store.columns_of(kind) for kind in kinds}
    required = {kind: _required_columns(kind, columns[kind]) for kind in kinds}
    text_columns = {kind: store.vector_text.get(kind) for kind in kinds}
    for kind in kinds:
        if kind in loader.MM_VECTOR_TEXT and text_columns[kind] is None:
            raise RuntimeError(
                f"这个库里 {kind} 的向量文本列**没有记下**（盘上 `vector_text` 里没有它），"
                f"而装载器要按 {loader.MM_VECTOR_TEXT[kind]!r} 现算向量——那会让"
                f"`verify()` 把这些实体报成缺 `vector`。请用 "
                f"`create_multimodel_store()` 重建这个库（它会把这份口径写进 schema.json）")

    seen: dict[tuple[str, str], int] = {}
    entities: list = []
    for lineno, payload in lines:
        kind = _checked_kind(payload, lineno, path, kinds)
        src_id = _checked_src_id(payload, lineno, path)
        cols = columns[kind]
        extra = sorted(key for key in payload
                       if key not in RESERVED_KEYS and key not in cols)
        if extra:
            raise cli.UsageError(
                f"{path}:{lineno} 有 {len(extra)} 个 schema 里没有的键：{'、'.join(extra)}"
                f" —— {kind} 声明过的列是：{', '.join(cols)}。多出来的键**不许静默丢**"
                f"（丢掉之后「按那一列查不到」看起来像它没那个属性），也**不许**隐式扩 "
                f"schema（schema 只能在建库那一刻定）；要么改输入，要么改 schema 后重建库")
        missing = [column for column in required[kind] if column not in payload]
        if missing:
            raise cli.UsageError(
                f"{path}:{lineno} 缺 {kind} 的必填列：{'、'.join(missing)} —— 这些列在关系"
                f"模式里是 NOT NULL 且没有默认值（`relational/schema.py` 的 DDL 是唯一一份"
                f"声明）；可空的列会自动填空（null）。整批中止，一行都没有写")
        identity = (kind, src_id)
        if identity in seen:
            raise cli.UsageError(
                f"{path}:{lineno} 与第 {seen[identity]} 行是同一个实体（{kind} {src_id}）"
                f" —— 引擎对同一个身份的第二次写是「换掉」（保留最后一条），在本命令里"
                f"那就是**静默丢掉前一条**；请自己决定留哪一条")
        seen[identity] = lineno
        try:
            entity = EntityKey(kind, src_id)
        except ValueError as exc:
            raise cli.UsageError(
                f"{path}:{lineno} 的 src_id={src_id!r} 不符合 {kind} 的身份契约（{exc}）"
            ) from exc
        # **可空填空**：没给的列一律落 `None`（引擎把"没有这一列"与"这一列是 null"
        # 读成同一件事，这里两样都写成显式的 null，好让"给了哪些列"看得见）。
        row = {column: payload.get(column) for column in cols if column != "src_id"}
        text_column = text_columns[kind]
        text = "" if text_column is None else (row.get(text_column) or "")
        # 裁定①（spec §6.2）：**没有文本的实体不欠向量投影** ⇒ `RowOp`（与载入器逐字
        # 同一条：`put(vector=None)` 对可向量化的 kind 会当场报错，而那是对的）。
        if text:
            entities.append(PutOp(entity, row, [float(x) for x in model.embed([text])[0]]))
        else:
            entities.append(RowOp(entity, row))
    store.put_many(entities)

    sealed = 0
    if seal:
        # 只封**盘上已经有边段的那些关系**（`edge_relations()`）：JSONL 不产生边，
        # 所以这里是 0——而"顺手给 follow 封一段空边段"会真的建出库里没有的东西。
        for relation in store.edge_relations():
            sealed += store.seal_graph(relation)
    return loader.multimodel_counts(store), sealed


def _checked_kind(payload: dict, lineno: int, path: Path, kinds: tuple[str, ...]) -> str:
    """这一行要投到哪张表（保留键 `kind`）。"""
    if "kind" not in payload:
        raise cli.UsageError(
            f"{path}:{lineno} 缺保留键 `kind`（它是「这一行是哪一种实体」，不是列；"
            f"这个库有行形态的 kind：{', '.join(kinds)}）")
    kind = payload["kind"]
    if kind not in kinds:
        raise cli.UsageError(
            f"{path}:{lineno} 的 kind={kind!r} 不是这个库声明过的实体 —— 有行形态的是："
            f"{', '.join(kinds)}（`follow` 是边、不是实体行，行契约里没有它）")
    return kind


def _checked_src_id(payload: dict, lineno: int, path: Path) -> str:
    """这一行的身份（保留键 `src_id`）。"""
    if "src_id" not in payload:
        raise cli.UsageError(
            f"{path}:{lineno} 缺保留键 `src_id`（身份：没有身份的行走不进这张表）")
    src_id = payload["src_id"]
    if src_id is None or (isinstance(src_id, str) and not src_id.strip()):
        raise cli.UsageError(
            f"{path}:{lineno} 的 `src_id` 是空的（{src_id!r}）：身份不许为空——"
            f"空身份与「没有身份」在库里分不开")
    return str(src_id)


def _required_columns(kind: str, columns: tuple[str, ...]) -> tuple[str, ...]:
    """这个 kind 上**不许为空**的列（JSONL 缺了它们 ⇒ 3）。

    来源是 `sentidb.relational.schema.TABLES` 的 DDL：`NOT NULL` **且没有 `DEFAULT`**。
    为什么它能当多模型库的可空性声明：多模型库的 `schema.json` 只记列名、不记空值约束，
    而 `loader.MM_SCHEMA` 与那七张表**逐列对应**（`loader` 自己的注释就是这么写的，
    判据 `tests/test_relational_loader.py` 钉着两份清单同集合）——"哪一列不许空"在
    本仓唯一的一份声明就是那张 DDL。
    `NOT NULL DEFAULT x` 的列不算必填：DDL 里给了兜底值，而"兜底值是什么"这种知识
    不该由导入器再发明一份（缺了就是没给，读出来是 null）。
    `src_id`（身份）由保留键给，不在返回值里。
    """
    table = next((name for name, kind_of in loader.MM_ROW_TABLES.items()
                  if kind_of == kind), None)
    if table is None:                    # 自定义 schema 的 kind：只有身份是恒定的
        return ()
    ddl = relational_schema.TABLES.get(table, {})
    return tuple(column for column in columns
                 if column != PK_COLUMN
                 and "NOT NULL" in ddl.get(column, "")
                 and "DEFAULT" not in ddl.get(column, ""))


# ============================================================================
# 读数与输出（任何一个数字都要能指回一个来源）
# ============================================================================


def _readings(store, counts: dict[str, int], *, source: str, input_path: Path, model,
              sealed: bool, seal_entries: int, elapsed: float) -> dict:
    """这次建库的**全部读数**（`--json` 的载荷；人读版本也从这一份渲染）。

    来源逐项：
    * 六种实体行数 / `follows` / `contents` —— `counts`（`--from-raw` 是
      `load_all_multimodel` 的返回值，`--from-jsonl` 是引擎自己的 `multimodel_counts`）；
    * `head` / `next_seq` / `vector_rows` / `vector_live` —— 库自己（提交点与向量段）；
    * `embedding` —— **盘上记的那个名字**（`store.embedding_recorded`），不是"我们以为
      建的是什么"：两者不一致时，该暴露的正是盘上那个；
    * `elapsed_s` —— 这一次的墙钟（`perf_counter`，从建库前到读数后），**实测**。
    """
    vector_rows = int(store.vector_rows)
    dead = len(store.vector_dead_records())
    dim = getattr(model, "dim", None)
    return {
        "store": str(store.path),
        "source": source,
        "input": str(input_path),
        "embedding": store.embedding_recorded,
        "dim": None if dim is None else int(dim),
        "rows": {table: int(counts[table]) for table in ROW_TABLES},
        "follows": int(counts["follows"]),
        "contents": int(counts["contents"]),
        "head": int(store.head),
        "next_seq": int(store.next_seq),
        "vector_rows": vector_rows,
        "vector_live": vector_rows - dead,
        "sealed": bool(sealed),
        "seal_entries": int(seal_entries),
        "elapsed_s": round(float(elapsed), 3),
    }


def _print_readings(readings: dict, counts: dict[str, int]) -> None:
    """人读版本：六种实体行数 / 边数 / 向量行数 / `head` / 耗时（spec §3.5）。"""
    dim = readings["dim"]
    print(f"库路径：{readings['store']}")
    print(f"来源：{readings['source']} {readings['input']}")
    print(f"向量模型：{readings['embedding'] or '未记录（老库）'}"
          f"（{'维度未知' if dim is None else f'{dim} 维'}；写进 schema.json 的就是这个）")
    print("实体行：" + " · ".join(
        f"{table} {readings['rows'][table]}" for table in ROW_TABLES))
    print(f"边：{readings['follows']}（follow）  contents：{readings['contents']}"
          f"（正文派生的那张表）")
    print(f"向量行：{readings['vector_rows']}（活 {readings['vector_live']}）")
    print(f"head：{readings['head']}  next_seq：{readings['next_seq']}")
    if readings["sealed"]:
        if readings["seal_entries"]:
            print(f"封存：是（{readings['seal_entries']} 条边段条目 —— 读路径从扫边段换成 CSR）")
        else:
            print("封存：没有边可封（JSONL 只有实体行、不产生边）")
    else:
        print("封存：否（`--seal` 才封；封不封是读性能的取舍）")
    # 载入器自己的两个读数（`--from-raw` 才有）：它们说的是"装载过程"，不是"库的结构"。
    if "answers_from_list" in counts:
        print(f"列表版胜出：{int(counts['answers_from_list'])}（同一条回答两个版本都在时，"
              f"取更完整的那一版）")
    if "puts" in counts:
        print(f"实体写入：{int(counts['puts'])} 笔（一批一次提交，不是一条一笔）")
    print(f"耗时：{readings['elapsed_s']} 秒")


# ============================================================================
# 失败清理（spec §3.6 / 判据 I-4）
# ============================================================================


def _close_quietly(store) -> None:
    """关库，**不让 close 的错盖掉真正的错**（半成品清理必须照样发生）。"""
    if store is None:
        return
    try:
        store.close()
    except BaseException:                # noqa: BLE001（清理路径上不许有第二个爆点）
        pass


def _discard(target: Path, *, existed: bool) -> None:
    """把这次建到一半的库删掉：**目录不存在**，不是"存在但空"（判据 I-4）。

    两种起点分开处理，因为"删谁的东西"不一样：

    * 目录是我们建的（进来时不存在）⇒ **整个删掉**，连父目录的不带（父目录不是我们建的）；
    * 目录是用户建的、进来时是空的 ⇒ 只删我们写进去的东西，**目录本身留着**
      （删一个用户自己建的目录不是本命令该做的事）。两种情形都收在"不留半个库"这一句下面。

    最后一道保险：文件系统根 / 家目录 / 当前目录 / 仓库根 / 含 `.git` 的目录
    **一律不删**，只在 stderr 上说清"这里我不敢删、请自己看一眼"。这条分支只在
    `--store` 被人指到那种地方时才会走到——而它比"少删一次"重要得多。
    """
    if not target.exists():
        return
    if _too_dear_to_delete(target):
        print(f"警告：{target} 看起来不是本命令建出来的库目录（文件系统根 / 家目录 / "
              f"当前目录 / 仓库根 / 含 .git 的目录），**没有删它**——请自己看一眼"
              f"这个目录里多了什么", file=sys.stderr)
        return
    if existed:
        for child in sorted(target.iterdir()):
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        return
    shutil.rmtree(target, ignore_errors=True)


def _too_dear_to_delete(target: Path) -> bool:
    """这个目录是不是"绝对不该被本命令删"的那几种（见 `_discard`）。"""
    resolved = target.resolve()
    if resolved == Path(resolved.anchor):                 # 盘根（`D:\` / `/`）
        return True
    if (resolved / ".git").exists():
        return True
    for anchor in (Path.home(), Path.cwd(), _repo_root()):
        anchor = anchor.resolve()
        if resolved == anchor or anchor.is_relative_to(resolved):
            return True                                     # 本仓根 / 家 / 当前目录或其祖先
    return False


def _repo_root() -> Path:
    """仓库根（`pyproject.toml` 所在的那一级，从本文件往上找；找不到就用当前目录）。"""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd()
