#!/usr/bin/env python
"""Task 14 的迁移实测：**把 `data/crawl/raw/` 装进一个 `MultiModelStore`，
再拿 `data/relational.db`（只读，另一个引擎）当真值逐表、逐行对拍。**

    python scripts/migrate_line5_task14.py            # 默认在临时目录里建库，跑完删掉
    python scripts/migrate_line5_task14.py --keep DIR # 把建好的多模型库留在 DIR 下

四条判据（🔴 块补齐的那五条里的前四条；第五条"oracle 不许调用被测代码"是**这一份的
实现方式**，不是一条读数）：

1. 迁移后**七张表的行数**与 `data/relational.db` 逐表相同；
2. 抽一条实体（赞同最高的那条回答），**它的各投影都在**（`verify(key).ok` 且
   `fully_verified`）；
3. 迁移后与 **SQLite oracle 逐行相同**（五张行段表逐列 + 派生出来的 `contents` 逐行）；
4. **每一个实体都真的经过一次"写一个实体"的入口**（§4.5 的可观测形式）：区分
   "读旧库 → 一次 `put()` 进新库"与"把新库挂到旧段表上"。**这条判据的口径改过两次**
   （口径史本身就是证据，见 `main()` 里那一段注释）：

   | 口径 | 生效于 | 真库读数 |
   |---|---|---|
   | `put` 调用 == 实体数 | Task 14 | 7410 == 7410（当时对） |
   | `put` + `put_row` == 实体数 | Task 19 裁定① 之后**本该**改成这样（没改 ⇒ 7387 ≠ 7410，红着） | 7387 + 23 == 7410 |
   | `put` + `put_row` + **批里的实体项** == 实体数 | Task 17 批提交之后 | 0 + 0 + 7410 == 7410，且**提交点只换 2 次** |

**oracle 的独立性**：真值由一个**裸 `sqlite3` 连接**从 `data/relational.db` 读出来
（`mode=ro`，一个字节都不写），它只 `SELECT`，不 import 本项目的任何模块。

**口径**：向量不由源数据给出（真数据里没有向量列），由 `HashingEmbedding(128)`
从正文现算——`answer`/`question`/`article`/`pin` 有向量投影，`user` 没有。

**Task 20 补的一步（spec §5.3.2）**：装载**完成**之后封存图侧（`migrate_into(…)` 里
那一句 `seal=True`），于是盘上除了 `follow.edges` 还有两份派生邻接（出/入 CSR）。
不封存的话三处都不会报错——读路径退回扫边段（答案一模一样）、`verify()` 不把
"未封存"算成缺口、上面那四条判据也没有一条问派生邻接在不在——**一个全绿的空缺**。
本例四条判据的**读数因此一个字不变**（实测：封存前后 `verify()` 的输出逐字相同）。

**Task 17 改的是提交粒度（spec §4.6.1）**：装载改走 `put_many`——实体一批、边一批。
判据 1–3 一个字没变（批提交不是另一条写路径：`tests/test_batch_commit.py` 里有一条
"一批写出来的库与逐条写出来的库**逐字节同形**"），而**提交点从 11525 笔降到 2 笔**。
`main()` 的输出里因此多了三行读数（实体入口的分项、没有文本的实体数、提交点被替换的
次数）——**它是"批到底有没有真的批起来"唯一不可伪造的读数**。

## 耗时（同一个数必须带口径：哪一次、哪台机器、哪一份数据）

| 读数 | 值 | 口径 |
|---|---|---|
| Task 14 那次 | **431.6 秒** | 见 spec §4.6 的实测表 |
| Task 18 那次（README:1227-1263 那段转录） | **381.3 秒** | 同一台机器、同一份 `data/relational.db` |
| **Task 17 改之前** | **337.4 秒 / 提交点 11525 次** | 本机，`_scratch/measure_task17_real_db_before.py`（装载路径一个字没改，只在类上加了 `_write_commit` 计数器） |
| **Task 17 改之后** | **21.2 秒 / 提交点 2 次** | 同一台机器、同一份 `data/relational.db`、同一条 `migrate_into`（`--keep build/mm_real_t17`） |

**四个数不是一件事**（机器/时刻/代码各不同），别把它们当成一个。

## 改之后（2026-10-02 实测，本机）

```
迁移：21.2 秒；库在 D:\\thinking\\数据库\\build\\mm_real_t17\\mm
判据 4：每个实体都经过一次『写一个实体』的入口
  实体入口：put 0 + put_row 0 + 批里的实体项 7387 + 批里的行项 23 = 7410  实体数 7410  一致
  边入口：  put_edge 0 + 批里的边项 4115 = 4115  边数 4115  一致
  没有文本的实体（`put_row` + 批里的行项）：23  （裁定① 的现场读数，该是 23）  一致
  提交点被替换 2 次（口径：`_write_commit` 被调用几次 = `commit.json` 被 `os.replace` 几次；
                    改之前是 11525 次）  一致
四条判据全过：True
```

**337.4 秒 → 21.2 秒（15.9×）**，提交点 **11525 → 2**。

### 批化**没有改变库的形状**（两个真库逐项比，`_scratch/compare_mm_real_task17.py`）

盘上同时留着批化之前的 `build/mm_real/mm` 与批化之后的 `build/mm_real_t17/mm`，
所以"形状没变"是**两个独立产物的对照**，不是"重建一个、看一眼它对"：

| 项 | 结果 |
|---|---|
| 七张表行数（users/questions/answers/articles/pins/follows/contents） | **逐表相同** |
| 五个行段 + 十七个 `.btree` + `nodes.map` + `follow.edges` 的**字节数** | **逐个相同** |
| `follow.out` / `follow.in` | **各 91,980 字节**（Task 20 的派生邻接**没在批化里丢**） |
| `verify()` 的 `ok` / `fully_verified` / `checked=11525` / `gaps=0` / `unverified=()` | 相同 |
| `node_count` / `edge_count` / `sealed` / `has_csr` / `embedding_recorded` | 相同 |
| `vector` 那一格（3720 → 3697）、`vectors.ids`/`vectors.seg` 的字节数、`schema.json` | **不同——但归属是 Task 19 裁定①**，不是 Task 17 |

最后那一行的归属是**证明过的**：只在旧库里有向量行的身份恰好 **23** 条，而那 23 条
正是真数据里**没有文本**的那些实体（用装载器自己的 `MM_VECTOR_TEXT` 从原始数据算出来，
集合相等）；`vectors.seg` 少的 **11,776 字节 = 23 行 × 512**（128 维 × 4 字节）；
`schema.json` 差的 121 字节是 `vector_text` 那一段（Task 19 才写进去的）。
**旧库是 Task 18 那次建的**（那时还没有裁定①），所以这 7 处不同全部来自那一次改动。
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sentidb.embedding.hashing import HashingEmbedding            # noqa: E402
from sentidb.identity import EntityKey                          # noqa: E402
from sentidb.multimodel import EdgeOp, RowOp                    # noqa: E402
from sentidb.relational import loader                           # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "crawl" / "raw"
DB = ROOT / "data" / "relational.db"
#: 判据 1（逐表行数）要比的表 ✓。2026-10-02 加了 `comments` ✓ ——
#: 不加的话**评论那张表根本不会被对拍** ✗：新库少装 3.7 万条评论也照样"一致" ✓，
#: 那正是这一条判据最该防的事 ✗。
TABLES = ("users", "questions", "answers", "articles", "pins", "follows", "contents",
          "comments")
#: 真数据里**没有文本**的实体数（= 走 `RowOp` / `put_row` 的那些，裁定①）。
#: 它是 Task 19 裁定① 在真库尺度上的现场读数：`put` 7387 + `put_row` 23 = **7410**。
#: **它是一个断言，不是一个可以随手改的默认值**——`data/` 不入库、这份数据是固定的，
#: 所以这个数变了就说明"哪一类实体被算成没有文本"这件事变了（那正是判据 4 要看的）。
#:
#: ⚠️ **2026-10-02 扩数据之后它从 23 变成 306**（`data/crawl/raw/` 从 80 个账号扩到 700）。
#: 上面那句"这份数据是固定的"**只对扩数据之前成立** ✗ —— 数据一扩，这个数**本来就该变** ✓。
#: 而"**库对不对**"不靠这个数：判据 2 的整库 `verify()` 才是判据
#: （扩数据后那一次：`ok=True fully_verified=True checked=91168 gaps=0` ✓）。
#: 口径：**现场读数要连着"哪一天、哪份数据"一起读**；改它的时候把日期写上 ✓。
#:
#: ⚠️ **2026-10-11 改名 + 降级** ✓：`TEXTLESS_ENTITIES` → `TEXTLESS_ENTITIES_FLOOR` ✓。
#: 它原来被当成一条**等式**用 ✗（`textless == 1037` ✓）⇒ 数据一长就红 ✓，
#: 而那次红**不是库坏了** ✗（多模型侧与 oracle 完全一致 ✓）⇒ 是"现场读数当成不变量" ✗。
#: 现在它是**下界** ✓（只多不少 ✓），真正的判据是**逐 kind 的 oracle 对照** +
#: 「**pin 是唯一大量空文本的那一类**」+「**每条评论都有正文**」✓ —— 那三条不会随数据长 ✓。
#:
#: 读数史（每一格都是**量出来的**，不是推的 ✓）：
#:
#:     2026-10-02 第一次扩数据       306
#:     2026-10-02 第二次扩数据      1,037
#:     2026-10-11 爬到 P1 之后      1,047
#:
#: 2026-10-11 那一次的**逐 kind**（与当时的进度探针同源的现场 ✓，探针未入库）：
#:
#:     question   0、answer **24**（原 14 ✓）、article 63、pin **960**、comment 0
#:
#: ⚠️ 唯一变的一格是 **answer 14 → 24** ✓ —— 而它**有明确解释** ✓：
#: P1 把 4,817 条"评论挂着的父回答"抓进来了 ✓ ⇒ `answers` 从 3,604 涨到 8,410 ✓，
#: 新进来的那批里有 10 条没有正文 ✓（被删/仅剩标题一类 ✓）。
#: **性质没变** ✓：pin 仍然贡献 96%+ ✓、comment 仍然是 0 ✓。
TEXTLESS_ENTITIES_FLOOR = 1037
#: 装载**该换几次提交点**（Task 17 的批提交）：实体一批、边一批。
#: 改之前是 11525 笔（7410 + 4115，每一笔都换一次 `commit.json`，实测 337.4 秒）。
EXPECTED_COMMITS = 2
#: 这一路算向量用的模型。**必须在建库那一刻就声明**（`create_multimodel_store(…,
#: embedding=…)`）：盘上的 `schema.json` 只有建库那一次能写"库是谁建的"，而
#: `load_all_multimodel` 只是往已建好的库里灌数据、它自己不建库。不声明的话，
#: 真库迁出来永远 `embedding_recorded is None` ⇒ 开库那道"同维度、不同模型"的校验
#: 对真库**一次都跑不到**（Task 15 Step 1 的洞，G121 现象一）。
#: 载入器随后用的就是 `store` 自己声明的这一个（不再各自默认一次）。
MM_MODEL = HashingEmbedding(128)
#: 五张行段表：表名 → (kind, 主键列)。**列名在这里抄一遍是刻意的**——oracle 的
#: 列名与多模型库的列名来自两份不同的声明（SQL 建表 vs `MM_SCHEMA`），
#: 抄错了就该在这里红，而不是被"同一份常量"掩盖过去。
#: 可向量化的 kind：**(kind, 表名, 文本列)** —— 与上面 `ROW_KINDS` **同一个理由** ✓：
#: 这两列名在脚本里**刻意抄一遍** ✓，为的是让"哪一边改了"在这里红 ✓，
#: 而不是被"两边 import 同一份常量"掩盖过去 ✓（那会让判据恒真 ✓）。
VECTOR_TEXT_COLUMNS = (("question", "questions", "title"),
                       ("answer", "answers", "body_text"),
                       ("article", "articles", "excerpt"),
                       ("pin", "pins", "body_text"),
                       ("comment", "comments", "body_text"))

ROW_KINDS = (("users", "user", "user_id"), ("questions", "question", "question_id"),
             ("answers", "answer", "answer_id"), ("articles", "article", "article_id"),
             ("pins", "pin", "pin_id"),
             # 评论（2026-10-02 加）：判据 3（与 SQLite oracle **逐行相同**）要认这张表 ✓。
             # 这也是**跨两条写入路径**的对拍：关系侧 `_load_comments` 与多模型侧
             # `_mm_comments` 读同一批文件 ✓ —— 两边口径一旦漂，这里当场红 ✓。
             ("comments", "comment", "comment_id"))


def counting_store(path):
    """建库，并把**提交入口的调用**数出来（判据 4 的独立读数）。

    数的是**真的被调用的次数**（换掉实例上的绑定方法），不是载入器自己报的计数——
    后者是"实现自己说的"，前者才是"外面看得见的"。

    ## 口径（Task 17 补，缺一条这个读数就会被读错）

    * `put` / `put_row` / `put_edge`：单笔入口各数各的；
    * `put_many`：**按批里的项数**数，而且**分类数**（实体 / 只写行 / 边）——
      "一个实体一次提交"这条判据在批里问的是"**每一项都是一个实体**"，
      所以计数要落到**项**上，不是落到**调用**上（落到调用上的话，批化之后
      这条判据会变成恒假：`put_many` 只被调了 2 次，而实体有 7410 条）；
    * `_write_commit`：**提交点被替换了几次**。它是"批到底有没有真的批起来"唯一
      不可伪造的读数——数据对了、索引对了、`verify()` 全绿，一个"逐个提交"的实现
      照样全绿，而它正是 Task 17 要消灭的东西（真库 11525 笔 → 2 笔）。

    **`_write_commit` 的计数器是在 `create()` 之后才装的**：建库自己会落一个空提交点，
    那一次不属于"装载付了几笔"。

    ⚠️ **口径必须与 `tests/test_oracle.py` 的 `_migrated` 逐字相同**：两边数的是同一件事
    （"每一个实体都经过一次『写一个实体』的入口" + 提交点被替换几次），而**两处不会
    同时被跑**（那一处在默认套件里，这一处在真库尺度那条路上）⇒ **分叉了不会有任何
    东西报出来**，直到下一次有人在真库上跑这条判据、看到一个与套件里不一样的读数为止。
    **数错一边就会得出相反的结论**（一边绿一边红，而两边都"有判据"）。

    `embedding=MM_MODEL`：建库时就声明这一路用的是哪个模型（见 `MM_MODEL` 的注释）。
    """
    store = loader.create_multimodel_store(path, embedding=MM_MODEL)
    calls = {"put": 0, "put_row": 0, "put_edge": 0, "put_many": 0,
             "batch_put": 0, "batch_row": 0, "batch_edge": 0, "commits": 0}
    real_put, real_row, real_edge = store.put, store.put_row, store.put_edge
    real_many = store.put_many

    def put(*args, **kwargs):
        calls["put"] += 1
        return real_put(*args, **kwargs)

    def put_row(*args, **kwargs):
        calls["put_row"] += 1
        return real_row(*args, **kwargs)

    def put_edge(*args, **kwargs):
        calls["put_edge"] += 1
        return real_edge(*args, **kwargs)

    def put_many(operations, *args, **kwargs):
        ops = list(operations)
        calls["put_many"] += 1
        for op in ops:
            if isinstance(op, EdgeOp):
                calls["batch_edge"] += 1
            elif isinstance(op, RowOp):
                calls["batch_row"] += 1
            else:
                calls["batch_put"] += 1
        return real_many(ops, *args, **kwargs)

    store.put = put                # type: ignore[method-assign]
    store.put_row = put_row        # type: ignore[method-assign]
    store.put_edge = put_edge      # type: ignore[method-assign]
    store.put_many = put_many      # type: ignore[method-assign]
    # **最后才装提交点的计数器**：`create_multimodel_store` 已经落过那一个空提交点了。
    real_commit = store._write_commit

    def write_commit(committed):
        calls["commits"] += 1
        return real_commit(committed)

    store._write_commit = write_commit       # type: ignore[method-assign]
    return store, calls


def migrate_into(store, raw_dir: Path) -> dict[str, int]:
    """把 `raw_dir` 装进**已经建好的** `store`，并**封存图侧**（Task 20 / spec §5.3.2）。

    ## 为什么单独一个函数

    `main()` 那条路要真数据（`data/crawl/raw/`，本机 Task 17 改之前实测 337.4 秒、
    Task 18 那次 381.3 秒——**两个数不是一件事**，口径见模块 docstring 那张表），
    而"**装载完成的库必须真的把派生邻接建出来**"这件事**必须有能跑的判据**：
    `tests/test_loader_seal.py` 直接调这个函数，用的是一份几十毫秒的小夹具。
    判据落在函数上、**不落在 `main()` 的打印上**——README 里那段迁移读数标注为
    "**Task 18 那一次的转录**"（带出处的旧读数不是假话；Task 17 之后的读数在
    报告与模块 docstring 里）。

    ## 为什么是 `load_all_multimodel` 而不是 `loader.load_all`

    后者是**按 store 类型分派**的那一处，它**不接** `seal`：分派者不知道调用方装完没有，
    让它替调用方决定，等于把"装载完成"变成一个猜测（spec §5.3.2 的裁定）。
    这个脚本明确建的就是 `MultiModelStore`（见 `counting_store`），所以直接点名那一条路。
    """
    return loader.load_all_multimodel(store, raw_dir, seal=True)


def oracle_rows(con, table, pk):
    """裸 SQL 读一整张表：`{主键: 值的元组}`（列序 = 建表序，由 `PRAGMA` 给出）。"""
    columns = [row[1] for row in con.execute(f"PRAGMA table_info({table})")]
    order = ", ".join(f'"{name}"' for name in columns)
    out = {}
    for row in con.execute(f"SELECT {order} FROM {table}"):
        values = dict(zip(columns, row))
        out[values[pk]] = tuple(values[name] for name in columns if name != pk)
    return columns, out


def store_rows(store, kind, columns):
    """多模型库一整张 kind：`{主键: 值的元组}`，**列序照 oracle 给的那一份**。

    ⚠️ 第一版按 `MM_SCHEMA` 的序出元组，而 oracle 按 `PRAGMA table_info` 的序——
    两边**列序不同**（`answers` 的 `author_id` / `question_id` 就是反的），于是逐行比对
    报出一批"值不同"，逐条看过去全是同一个值换了个位置。**对拍必须先对齐列名**：
    按下标对齐的对拍量的是"两份声明的列序一样不一样"，不是"数据一样不一样"。
    """
    out = {}
    for _key, row in store.all_rows(kind):
        out[row["src_id"]] = tuple(row.get(name) for name in columns)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="把真数据迁移进多模型库并与 SQLite 对拍")
    parser.add_argument("--keep", default=None, metavar="DIR")
    args = parser.parse_args()

    if not RAW.is_dir() or not DB.is_file():
        print(f"真数据不在本机：{RAW} / {DB}（data/ 不入库）")
        return 2
    keep = Path(args.keep).resolve() if args.keep else None
    if keep is not None and (keep == ROOT / "data" or (ROOT / "data") in keep.parents):
        raise SystemExit("工作目录不许落在 data/ 里")

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    work = keep or Path(tempfile.mkdtemp(prefix="task14_migrate_"))
    if keep is not None and keep.exists():
        shutil.rmtree(keep)
    work.mkdir(parents=True, exist_ok=True)
    ok = True
    try:
        store, calls = counting_store(work / "mm")
        started = time.perf_counter()
        counts = migrate_into(store, RAW)
        seconds = time.perf_counter() - started
        print(f"迁移：{seconds:.1f} 秒；库在 {work / 'mm'}")

        # ---- 判据 1：七张表行数逐表相同 ----
        truth = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
        print("\n判据 1：七张表的行数")
        print(f"  {'表':<10} {'新库':>8} {'oracle':>8}")
        for table in TABLES:
            same = counts[table] == truth[table]
            ok &= same
            print(f"  {table:<10} {counts[table]:>8} {truth[table]:>8}  {'一致' if same else '!! 不一致'}")
        print(f"  answers_from_list（规则 1 的现场读数）= {counts['answers_from_list']}")

        # ---- 判据 2：抽一条实体，它的各投影都在 ----
        top = con.execute("SELECT answer_id FROM answers WHERE body_text <> '' "
                          "ORDER BY voteup_count DESC LIMIT 1").fetchone()[0]
        key = EntityKey("answer", top)
        one = store.verify(key)
        report = store.verify()
        print(f"\n判据 2：抽 answer:{top} 逐条验投影")
        print(f"  ok={one.ok} fully_verified={one.fully_verified} gaps={list(one.gaps)}")
        print(f"  整库 verify：ok={report.ok} fully_verified={report.fully_verified} "
              f"checked={report.checked} gaps={len(report.gaps)} "
              f"projections={report.projections} unverified={report.unverified}")
        ok &= one.ok and one.fully_verified and report.ok and report.fully_verified

        # ---- 判据 3：逐行相同 ----
        print("\n判据 3：与 SQLite oracle 逐行相同（同一批列、同一个序）")
        for table, kind, pk in ROW_KINDS:
            ocols, truth_rows = oracle_rows(con, table, pk)
            # **列名对齐**（去掉主键那一列），不按下标：两份声明的列序本来就不一样。
            columns = [name for name in ocols if name != pk]
            mine_rows = store_rows(store, kind, columns)
            same = mine_rows == truth_rows
            ok &= same
            if not same:
                only_mine = sorted(set(mine_rows) - set(truth_rows))[:3]
                only_truth = sorted(set(truth_rows) - set(mine_rows))[:3]
                diff = [(k, mine_rows[k], truth_rows[k]) for k in
                        sorted(set(mine_rows) & set(truth_rows))
                        if mine_rows[k] != truth_rows[k]][:3]
                print(f"  {table:<10} 不同：多 {only_mine} 少 {only_truth} 值不同 {diff}")
            else:
                print(f"  {table:<10} {len(mine_rows)} 行逐列相同")
        truth_contents = {row[0]: (row[1], row[2], row[3]) for row in
                          con.execute("SELECT content_id, owner_type, owner_id, body_text"
                                      " FROM contents")}
        mine_contents = loader.contents_rows(store)
        same = mine_contents == truth_contents
        ok &= same
        print(f"  {'contents':<10} {len(mine_contents)} 行（派生）"
              f" {'逐列相同' if same else '!! 不同'}")
        if not same:
            print(f"    多 {sorted(set(mine_contents) - set(truth_contents))[:3]} "
                  f"少 {sorted(set(truth_contents) - set(mine_contents))[:3]}")

        # ---- 判据 4：每个实体都真的经过一次"写一个实体"的入口 ----
        #
        # **这条判据被 Task 19 的裁定① 取代过一格，又被 Task 17 的批提交取代过一格**
        # （"取代三条件"：保留其余全部断言 / 新断言不少于旧的 / 写明被谁取代与旧读数）：
        #
        # * **旧读数（Task 14 那次，判据原话）**：`put` 调用 == 实体数 == 7410。
        #   它在 **Task 19 的裁定①** 之后就是**假**的：23 条没有文本的实体走 `put_row`
        #   （不写向量行，因为它们没有东西可向量化）⇒ `put` 是 **7387**、`put_row` 是 23，
        #   而这条判据只数了 `put` ⇒ 它在真数据上**红着**，只是那条路不进默认套件
        #   （一个全绿的空缺）。
        # * **现在**：实体分两个入口（`put` / `put_row`），而 **Task 17** 之后它们
        #   **都在批里**（`PutOp` / `RowOp`）⇒ 计数落到**批里的项**上。
        #   判据的意思一个字没变："**每一个实体都真的经过一次『写一个实体』的入口**"
        #   ——这正是"读旧库 → 一次 put() 进新库"与"把新库挂到旧段表上"的分界。
        entities = sum(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                       for table, _kind, _pk in ROW_KINDS)
        edges = truth["follows"]
        written_entities = (calls["put"] + calls["put_row"]
                            + calls["batch_put"] + calls["batch_row"])
        written_edges = calls["put_edge"] + calls["batch_edge"]
        textless = calls["put_row"] + calls["batch_row"]
        print("\n判据 4：每个实体都经过一次『写一个实体』的入口（§4.5 的可观测形式）")
        print(f"  实体入口：put {calls['put']} + put_row {calls['put_row']} + "
              f"批里的实体项 {calls['batch_put']} + 批里的行项 {calls['batch_row']} "
              f"= {written_entities}  实体数 {entities}  "
              f"{'一致' if written_entities == entities else '!! 不一致'}")
        print(f"  边入口：  put_edge {calls['put_edge']} + 批里的边项 {calls['batch_edge']} "
              f"= {written_edges}  边数 {edges}  "
              f"{'一致' if written_edges == edges else '!! 不一致'}")
        ok &= written_entities == entities and written_edges == edges
        # ⚠️ **2026-10-11 改**：这里原来是 `textless == TEXTLESS_ENTITIES` ✗ ——
        # 把一个**现场读数**当成了不变量 ✓（本仓库反复栽的那一类 ✗）。
        # 实测：数据一长它就红 ✓（`1037 → 1047` ✓），而**多模型侧与 oracle 完全一致** ✓
        # ⇒ 红的从来不是库 ✗，是那个写死的数 ✓。
        #
        # 改成两条**性质** ✓（合计数只做下界 ✓）：
        #   ① 只多不少 ✓（比旧读数还少才可疑 ✗ —— 那说明有实体丢了文本 ✓）；
        #   ② 「**pin 是唯一大量空文本的那一类**」✓ + 「**每条评论都有正文**」✓
        #      —— 见下面那段逐 kind 的分解 ✓。
        # 这两条**数据再长也不会红** ✓（除非性质真的变了 ✓ —— 那时才该红 ✓）。
        print(f"  没有文本的实体（`put_row` + 批里的行项）：{textless}  "
              f"（2026-10-11 的读数是 {TEXTLESS_ENTITIES_FLOOR}；只多不少）  "
              f"{'合理' if textless >= TEXTLESS_ENTITIES_FLOOR else '!! 比旧读数还少，可疑'}")
        ok &= textless >= TEXTLESS_ENTITIES_FLOOR
        # ---- 逐 kind 分解：**从 oracle 独立算一遍** ✓（2026-10-02 加）
        #
        # 上面那个是合计数（会随数据长 ✓，306 -> 1037 ✓）；而这一条要防的是
        # "**哪一类**实体被算成没有文本" ✓ —— 那才是 `TEXTLESS_ENTITIES_FLOOR` 注释里
        # 自己写的口径 ✓。
        #
        # ⚠️ 分解**必须从另一个来源算** ✗：把多模型侧的计数按 kind 再切一遍，
        # 那还是自己跟自己比 ✓（与刚修掉的两条恒真断言同一类问题 ✗）。
        # oracle 是 `loader.load_all` 装的 ✓ —— 关系侧那条**不同的**加载路径 ✓ ⇒
        # 两个来源对不上，说明有一类的判法漂了 ✓。
        per_kind = {}
        for kind, table, column in VECTOR_TEXT_COLUMNS:
            per_kind[kind] = con.execute(
                f"SELECT COUNT(*) FROM {table} "
                f"WHERE {column} IS NULL OR {column} = ''").fetchone()[0]
        oracle_textless = sum(per_kind.values())
        print("  逐 kind（oracle 独立算的）："
              + "、".join(f"{k}={v}" for k, v in sorted(per_kind.items())))
        print(f"  oracle 合计 {oracle_textless}  vs  多模型侧 {textless}  "
              f"{'一致' if oracle_textless == textless else '!! 不一致'}")
        ok &= oracle_textless == textless
        # ---- "这一格的性质没变" ✓（2026-10-11 加）
        #
        # 合计数**会随数据长** ✓（306 → 1037 → 1047 ✓），所以它只能当**下界** ✓。
        # 而下面这两条形状**不随数据长** ✓ —— 数据再扩，也不该冒出"**另一类**实体
        # 开始被算成没有文本" ✗，更不该出现"评论没有正文" ✗（每条评论都有 ✓）。
        if oracle_textless:
            bulk = max(per_kind, key=lambda k: per_kind[k])
            share = per_kind[bulk] / oracle_textless
            shape_ok = bulk == "pin" and share >= 0.9
            print(f"  空文本的**形状**：最大的一类是 {bulk} "
                  f"（{per_kind[bulk]:,} / {oracle_textless:,} = {share:.0%}）  "
                  f"{'与 2026-10-02 的口径一致 ✓' if shape_ok else '!! 形状变了'}")
            ok &= shape_ok
            # 评论**必须 0** ✓：这一条是**真判据** ✓ —— 不是"读数"，是"性质" ✓。
            # 它红了只有一个解释：评论正文没被抓到 / 没被装进来 ✓。
            comment_textless = per_kind.get("comment", 0)
            print(f"  评论里没有正文的：{comment_textless}  "
                  f"{'✓（每条评论都有正文）' if comment_textless == 0 else '!! 评论正文丢了'}")
            ok &= comment_textless == 0
        print(f"  提交点被替换 {calls['commits']} 次（口径：`_write_commit` 被调用几次 = "
              f"`commit.json` 被 `os.replace` 几次；改之前是 11525 次）  "
              f"{'一致' if calls['commits'] == EXPECTED_COMMITS else '!! 不一致'}")
        ok &= calls["commits"] == EXPECTED_COMMITS
        print(f"  批：put_many 被调用 {calls['put_many']} 次，批里 "
              f"实体项 {calls['batch_put']} + 行项 {calls['batch_row']} + "
              f"边项 {calls['batch_edge']}")
        print(f"  （载入器自己报的 puts={counts['puts']}，与『实体入口』那个读数必须相同："
              f"{counts['puts'] == written_entities}）")
        ok &= counts["puts"] == written_entities

        print(f"\n四条判据全过：{ok}")
        return 0 if ok else 1
    finally:
        con.close()
        if keep is None:
            shutil.rmtree(work, ignore_errors=True)
        else:
            print(f"库留在：{keep / 'mm'}")


if __name__ == "__main__":
    raise SystemExit(main())
