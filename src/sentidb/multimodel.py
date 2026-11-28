"""多模型存储：一个 kind 一张行段 + 每列一棵 B+ 树，**一次 `put()` 落三个投影**；关系投影、I-MODEL 校验、统一提交都在这里。

## 统一提交（spec §4.3）：提交点是 `commit.json`

**一次提交 = 一个实体及其全部投影。** 崩在任何一步 ⇒ 该实体的三个投影全在或全不在。

`SegmentDirectory` 管的是 `seg-NNNN.*` 那套段文件，而这里从 Task 5 起就是 `<kind>.rows` + `idx-<表>-<列>.btree` 的固定布局——**它根本没有段表**。所以本模块实现的是同一条裁定的另一个落点：一个 `commit.json`，内容 = 每个追加式投影文件**已提交的字节长度**，用 `.tmp` + `os.replace` **一次换掉**（与 `manifest.json` 同一个机制、同一条原子性论证）。读取入口只有提交点，所以：

    崩在提交前 ⇒ 尾巴是孤儿（进程内失败当场 `_rollback`，被 kill 则下次 `_recover`）
    崩在提交后 ⇒ 提交过的一整份可见
    两者都不会被读，因为读取入口只有「提交点里说有的那些字节」

**先写数据、再换提交点**的顺序也是承重的：反过来会在崩溃之后留下一个指向**还没落盘的字节**的提交点，而那表现成「读到半条 JSON」——比少一行难查得多。

**按字节切，不按行数**：按字节切出来的**一定**是一条完整记录；存行数的话第 N 行取到的是别人的数据，而那种错**在数值上完全看不出来**。索引（`idx-*.btree`）**不进提交点**：它是派生结构，随时能从行段重建，也随时会少一条而被 `verify()` 报出来——把它绑进提交点只会让每一次写都变成一次整库提交。

**一行必须守住的顺序：派生结构在提交之后才动。** 反过来（先写索引再提交）时，崩在中间会留下一条指向「提交点里没有的字节」的索引条目，而按它去读是**越界**，不是少一行。

**顺序也是可观测的：三个测试钩子**（`_fail_after` / `_pause_before_commit` / `_pause_after_commit`）都当场校验形状（拼错的钩子会**静默地什么都不炸**）。判据见 `tests/test_unified_commit.py` 的三条 kill 用例：崩在提交前 ⇒ 全不在、崩在提交后 ⇒ 全在、已提交的边留而没提交的边连节点号都不留。

## `nodes` 映射段（spec §5.3.1）

- `nodes.map` 一行一条 `{'node': i64, 'kind': …, 'src_id': …}`，与边记录在同一次 `os.replace` 里换上去（`put_edge` 一次提交两个投影）
- 节点号**从 0 递增、分配后永不变**（跨重开、跨 compaction 都不变），下一个要分配的号在提交点里（`nodes_next`）
- `verify()` 里 `node` 的语义因此两头都钉住：**有图段而没有映射段** ⇒ 进 `unverified`；**映射段缺了某个端点** ⇒ 边段那条边被逐条点名，而「从图查询拿到的结果回不到身份」当场报错，不静默返回空表

## 向量投影（spec §5.1）：`vectors.seg` + `vectors.ids` + 提交点里的死行表

- 定长 `dim×4`（小端 float32）+ 一行一条 JSON 的身份表；`dim` 由**第一条向量**定
- 同一个身份换一条向量 = **追加一行 + 把旧行记死**。死行表放在提交点里，因为「追加 + 记死」必须在同一个 `os.replace` 里换上去：只追加不记死的实现会让 I-MODEL 的「恰好一行」当场破；就地覆盖也不行——那会让「新向量 + 旧行」在崩掉之后同时可见，而那种不一致**在键级别看不出来**
- `verify()` 里的 `vector` 由 `_sync_providers` 唯一决定：**写过第一条向量之后**才接上，在那之前 `unverified` 里那个 `vector` 是实话

## 版本账（spec-1 §6.2）：`versions.log` 是事实来源，`versions-by-key.tsv` 是派生索引

- `versions.log`：一条区间 **17 B** `<BQII>`（`kind` 是 `KIND_CODE` 的码、`seq`、`start_row`、`n_rows`），**无文件头**，进 `lengths`，写入点在 `_commit_atomically()` **之前**（与墓碑同一规则）。它**不可重建**（行段没有 `seq` 列、`commit.json` 只存 HEAD）⇒ 是事实来源。
- `versions-by-key.tsv`：一行一个区间、**只带一个 `src_id`**，所以合并区间必须**同 kind + 同 key + 同 seq + 行号正好接上**四条同时成立（允许跨 key 合并会让另一个 key 凭空少一版，且没有任何判据抓得到）。它遵守「追加式有序 run」：每次提交追加一个按 `(kind, _sort_key(src_id), start_row)` 有序的 run，**不保证整文件有序**。
- **本笔没有版本区间 ⇒ 一个字节都不写、也不创建文件**（`put_edge` / 纯删的批都走到这里）：无条件写 `b""` 会造出 0 字节文件并进 `lengths`，改变「边库的文件集合」。
- **回滚与提交两处都清** `_pending_versions`：只清提交那一处的话，下一笔会把**已回滚那一笔的版本行**写进事实来源，而 `verify()` 不看 `versions.log` ⇒ 绿着错、零判据。提交之后**这三份版本账读数**（`_version_log` / `_versions` / `_versions_by_key`）**不增量追加**：`_forget_read_caches()` 把它们置空，下一次读按**新提交点**重读。理由与另外四份不同——向量/节点的四份读缓存走 `list.append` / `dict[k]=v` 增量（`docs/18` §11.3），而版本账每笔追加的是**一整段 run**、`_versions` 还是**元组** ⇒ 每笔拼接一次就是 O(N)，N 笔累积成 O(N²)。
- **读侧必须按 `lengths` 切片**（`_read_version_log(committed_size=…)` 与 `_committed_version_index_lines()`）：崩在提交前留下的 17 B 尾巴因此读不进来（**删掉切片会红**）。`_load_versions()` 排在 `_recover()` 之后只是**防御性顺序**，不是保护：挪到它之前是**等价变异**。**别把顺序当成不变量、也别为它加结构断言。**
- **id 里有控制字符 ⇒ 写侧拒绝**（`_version_index_key`）：`\\t` / 换行类字符会让 5 列布局当场坏掉，而那是**下一次开库**才报的错。`.tsv` 坏了就**重建**，不要修字节。
- **迁移基线（`seq = 0`）的入口**：`_register_version(key, row_id, seq=0)`。**基线不许与正常提交同笔**：一笔里混两个 `seq` 会让「整笔一个 run」（写侧）与「相邻同 seq 切 run」（重建）给出不同字节 ⇒ `rebuilt != first` 且不报错，所以 `_write_versions()` 当场拒。

## 墓碑的边界（已经消掉的一条）

行段的墓碑原来只在进程内有效 ⇒ 「同一个身份写第二遍」下掉的旧行**重开之后会回来**，而 `verify()` 会把它报成「派生结构与事实来源对不上」。**这条边界现在没有了**：`<段名>.del` 接上了（见 `row_segment.py` 的「墓碑的作用域」一节），钉它的用例钉的是**保证**：重开之后那一行不回来、`verify()` 干净。**向量侧一直是另一条路**：它的死行表在提交点里，所以从来不在这条边界的射程内。

## 三条设计决定

1. **行段是事实来源，索引全是派生的。** 所以删掉索引文件，结果必须不变（用例钉着「取数动作变多、答案不变」）。反过来写（索引里存行）会让「索引坏了」变成「数据丢了」。
2. **`row_reads` 是给判据用的计数器**，不是优化。它让「取数动作变多了」这件事可以被断言。**一次 `_row_at` 算一次取数**。
3. **每个 kind 一张表 + 一组索引**，索引文件按 `idx-<表>-<列>.btree` 命名。一列一个文件（而不是一个大索引文件）：段的提交粒度就是文件，一列一个文件才能让「只重建某一列的索引」成为可能。

## 索引键的两处必须与计划原文相反（G107：身份与序）

**（一）索引键的第二个元素是「被扫的那一列的值」，第三个才是实体的 `src_id`。** 只放前两个时扫数值列会把**赞同数**当回答 id 返回，而且**不报错**。修法：键是 `(kind, 值的保序形式, src_id 的保序形式)`，扫出来用第三个元素拼回 `EntityKey`。

**（二）`_sort_key = str(值)` 的字典序不是数值序。** `"100" < "50"`，于是 `range((kind,"50"), (kind,"120"))` 在数字列上是一个**空区间**。修法：非负整数按**长度前缀 + 定长数字**编码（`"1" → "0011"`、`"10" → "00210"`、`"100" → "003100"`，字典序恰好是数值序），文本按原样。**负数当场报错**：定宽补码没做，而「静默按字典序排」是上面那条错的重演。

## 计划没写、但必须有的三处

1. **索引集合要显式声明**（`indexes=` / `DEFAULT_INDEXES`）。`BTreeFile` 的键有上限：一页（4096 字节）在 `order` 个键 + 各自 u64 值的约束下只能装 `max_key_bytes(order)` 字节的键。正文实测最长 38,087 字（≈114KB utf-8）——拿它当索引键不是「慢」，是**页面溢出**。所以长的文本列不声明为索引；`scan_index` 打到没索引的列时**退回全表扫**（结果一样，取数动作多）。
2. **索引文件被删掉之后，下一次写要把它重建出来**，不能现建一棵空树就往上放新行：那样这棵索引只有新行，**查出来少行而不报错**（`_index_for_write` 的「自愈」）。同样的道理给了 `rebuild_indexes()`。
3. **每一行自带身份（载荷里第一个键就是 `src_id`）。** 不存它的话，「索引是派生的」这句话是空的——索引坏了根本重建不出来。调用方若在 `values` 里也给了 `src_id`，必须以 `key` 为准，**不一致当场报错**。

## I-MODEL 校验（`verify()`）

spec §6 的脊椎。这个校验器必须同时钉住两头：**能报出缺口**（哪一条实体、缺哪个投影——一个「永远 `ok`」的校验在生产里等于没有），且**报得太多也是错**（用例断的是**完整的缺口集合**加上「验了多少条」的正面读数）。

三个读数缺一不可（见 `VerifyReport`）：`gaps`（实体级的缺口，指名道姓）、`structural`（派生结构与事实来源的逐条/计数对拍）、`unverified`（这个库**该验、但今天没有投影可验**的名字——**显式说出来，不静默**，否则「验不了」与「验过了、没问题」在读数上长得一模一样）。

### 投影是可插拔的

本 Task 定的是**校验侧的协议**：一个投影只要回答 `name` / `kinds()` / `keys()` / `contains(key)`；行投影由本模块内置，向量投影与图投影（`nodes` 映射段）由 `put()` 接上来。**校验一律读事实来源，不读派生结构**：行投影逐行扫段（不走主键索引），图侧直接解盘上的 `.out`/`.in`。读派生结构的话，「索引缺一条」会表现成「这条实体没有行」——同一处损坏被报成另一个投影的缺口，而报告的全部用处就是指明是哪一处。

## 多模型查询落在**这个类**上（计划原文写的是 `db.py`，那是错的）

在 `SentiDB` 上做这条查询，等于把刚消掉的「两个库之间那座桥」又请回来。而这个类今天**已经拥有全部三个投影**，**而且只有一个提交点**——所以 `hybrid` 落在这里。判据要能区分这两者：新的 `hybrid` **不接受 `content_ids=`**，没有那个参数就写不出两库版本。

### 三种顺序，与「读数为什么必须逐个断具体值」

`graph_first` / `relational_first` / `vector_first` 三条路**取数完全不同**，而 `auto` 只在前两条之间按代价选（`_choose`）。读数是 `HybridResult.work` 的四个计数（`WORK_KEYS`）。

**「三种顺序结果相同」对一个忽略 `order` 的实现恒真**，而「读数两两不同」**也不够**——往 `work` 里塞一个「顺序名」字段就能让三个元组不同。所以判据断的是**每一路四个读数的具体值**。

### 代价算术只有一处

两种顺序的毫秒数（以及翻转点 `m*`）由 `optimizer.cost.hybrid_score_costs` 算，再写一遍公式就有了第二份权威，而两份不一致时两边都「能跑」、只是选了不同的路。

### `m` 是**数出来的**，不是估的

`m`（关系侧候选数）进了代价比较，而按列统计里**没有「作者 ∈ 关注集合」这一维**，所以只能枚举一次。那一次枚举**同时就是 `relational_first` 那条路的取数**，于是它被复用；另外两条路要再读一遍自己的——多出来的那一笔记在 `planning_rows` 里。
"""
from __future__ import annotations

import contextlib

import hashlib
import json
import math
import os
import shutil
import stat as stat_module
import struct
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from sentidb.embedding.base import embed_queries
from sentidb import fastjson
from sentidb import parallel
from sentidb.identity import (HAS_ROW, VECTORIZABLE, EntityKey, _coerce_kind)
from sentidb.index.btree_file import PAGE_SIZE, BTreeFile
from sentidb.predicate import And, Compare, InSet
from sentidb.storage.csr import CSR
from sentidb.storage.graph_segment import GraphSegment
from sentidb.storage.row_segment import RowSegment
from sentidb.storage.segment_kind import (EDGE_TOMBSTONE_HEADER,
                                          ROW_TOMBSTONE_HEADER,
                                          ROW_TOMBSTONE_RECORD, Busy, Corrupt,
                                          SegmentKind, TOMBSTONE_SUFFIX,
                                          UnsupportedFormat,
                                          derived_suffixes,
                                          rebuild_placeholder_note, suffix_of)
# 目录锁：`DataDirBusy` 是**内部类型**，出这个模块之前要转抛成 `Busy`（Z10）。
from sentidb.storage.lockfile import DataDirBusy, DataDirLock

#: 主键那一列的名字。**它无条件维护**，不在 `indexes` 里声明（它就是身份本身）。
PK_COLUMN = "src_id"

#: 行段载荷的编码。json = 一行一段 JSON（历史格式，缺省）；
#: zlib-blocks = 8 KB 块级压缩（见 storage/row_blocks.py）。
#: **缺省永远是 json**：写进 schema.json 的那个键只在非缺省时出现，
#: 于是现有快照与残尾期望值的字节一个都不变。
ROW_ENCODING_JSON = "json"
ROW_ENCODING_BLOCKS = "zlib-blocks"
ROW_ENCODINGS = (ROW_ENCODING_JSON, ROW_ENCODING_BLOCKS)

#: 统一提交点（spec §4.3）的 manifest：一次 `os.replace` 换掉"哪些字节算数"。
COMMIT_MANIFEST = "commit.json"
COMMIT_TMP = "commit.json.tmp"
#: `snapshot()` 落的口径标记（spec-1 §8.1 裁定③）：见到它就**强制** `recover='report'` 并禁写，
#: 把「快照必须以 no-truncate 打开」变成机械约束——按缺省打开一份快照也不会截掉活库的字节。
SNAPSHOT_MARKER = "SNAPSHOT.json"
#: manifest 的格式版本。**形状变了就改它**：不认识的版本必须当场报错（按「大概差不多」读下去的后果是
#: 「提交点指向错误的字节」）。翻到 2 是为了让旧代码在 `from_payload()` 的版本门拒开新库——旧代码读新库会
#: 把 `vector_dead` 读成空集，被换掉的向量**全部复活且不报错**；也**不要**补写 `vector_dead: []` 来
#: 「让窗口看起来消失」：同样复活，而症状更隐蔽。
COMMIT_FORMAT = 2

#: 关系段（行段）的主文件后缀——与 `segment_kind` 一处取，不在这里手写 `.rows`。
ROW_SUFFIX = suffix_of(SegmentKind.ROW)
#: 图段的主文件后缀（`.edges`），必须与 `GraphSegment` 认的那一个相同（否则同一段会派生出不同的 CSR 路径）。
EDGE_SUFFIX = suffix_of(SegmentKind.GRAPH)

#: 向量投影（spec §5.1）：定长 `dim×4` 的段 + 一行一条 JSON 的身份表；名字由本模块定，后缀与 `segment_kind` 一致。
VECTOR_FILE = f"vectors{suffix_of(SegmentKind.VECTOR)}"
VECTOR_IDS = f"vectors{derived_suffixes(SegmentKind.VECTOR)[0]}"
#: 向量的**死行表**（spec-1 §4.2）：20 B `<IQQ>` = `row:u32 + born_seq:u64 + dead_seq:u64`，**无文件头**，进 `lengths`。
#: 只记「死在哪个号」挡不住「生在 `s` 之后」⇒ 记录里带 `born_seq`（理由见 `_Committed` 的 docstring）。
VECTOR_DEAD = "vector_dead.log"
#: 死行记录的打包/解包器。`calcsize == 20`——格式、契约表、用例三处是同一个数。
_DEAD_REC = struct.Struct("<IQQ")
#: `EntityKey ↔ i64 node_id` 的映射段（spec §5.3.1）。`.map` 是刻意的：它不是向量段那种派生 `.ids`，而是跨模型的节点号表。
NODE_FILE = "nodes.map"

#: 关系名 → 边记录里的 `kind`（u8）。不注册就写边 ⇒ 当场报错：静默给个 0 会让两种关系在盘上一模一样。
EDGE_KINDS: dict[str, int] = {"follow": 0}

#: 多模型查询的基表：showcase 问的是**回答**（`question` 上没有「作者」「赞同数」两列，泛化是另一件事）。
HYBRID_KIND = "answer"

#: 执行顺序。三条都带 `_first` 后缀（好让「哪一步先」在读数里一眼可见）；`auto` **只在前两者之间选**（见 `_choose`）。
HYBRID_ORDERS = ("auto", "graph_first", "relational_first", "vector_first")

#: `HybridResult.work` 的键集合。**写在一处**：多一个少一个都要改这里，判据对着它断。
WORK_KEYS = ("graph_nodes", "relational_rows", "vector_scored", "planning_rows")

#: 定长向量的打包格式（小端 float32，与线 3 的向量段同一个数）。
_VEC_FMT = "<{dim}f"

#: 批量打分的**分块行数**：一次只把这么多行读成单精度块（512 维 ⇒ 20000×512×4 ≈ 41 MB）。
#: 切分对象是**库里的全部候选向量**，不是「要几条结果」——`k` 只决定最后留几条。
_VECTOR_SCORE_CHUNK = 20000
#: 批量打分每一块**最多读多少字节**的单精度数据：维度不是 512 时按它把行数往下压，
#: 免得「2 万行」这个数在 1024 维的库上把单块撑到 82 MB。
_VECTOR_SCORE_CHUNK_BYTES = 41_000_000
#: 批量点积的**列切片**：中间块 = 行数 × 列数 × 8 B，2 万行 × 32 列 ≈ 5 MB。
#: 单精度只用于存储，点积与平方和在这里升到 float64 **累加**（与 `_cosine` 同一个双精度口径）。
_VECTOR_SCORE_COLS = 32


# `UnsupportedFormat` 住在 `storage/segment_kind.py`：`row_segment` / `graph_segment` 也要用它，而它们在本模块的
# 依赖链下面 ⇒ 定义在这里再反向 import 就是循环。本模块仍 `from … import` 并对**外可用**，判据不变：它继承
# `ValueError`、消息里有 `UNSUPPORTED_FORMAT` 与重建命令。


def _rebuild_hint() -> str:
    """「这个库得重建」时**必须**附在报错后面的那一段（spec-1 §3.4：报错与照做是两件事）。

    口径按 `scripts/migrate_line5_task14.py` 的**真实行为**：`--keep DIR` 指向已存在的目录时脚本先
    `shutil.rmtree(DIR)`，库最终落在 `<DIR>/mm`，还要求 `data/crawl/raw` 与 `data/relational.db` 都在。
    所以这里**只**能出现 `<新的空目录>` 这个占位符——出现一个「把库目录填进去」的形状，照做的代价是整库被删。
    """
    return (
        "UNSUPPORTED_FORMAT：这个库要用**原始数据重建**（不是就地改），重建命令："
        "python scripts/migrate_line5_task14.py --keep <新的空目录>"
        "——库会落在 `<新的空目录>/mm`；"
        + rebuild_placeholder_note()
        + "需要 `data/crawl/raw` 与 `data/relational.db`（缺了脚本退 2）。")


def _vec_of(dim: int) -> struct.Struct:
    """`dim` 维向量的打包/解包器。**dim 变了就不是同一个向量空间**，两处共用这一处。"""
    if isinstance(dim, bool) or not isinstance(dim, int) or dim < 1:
        raise ValueError(f"向量的维度必须是 ≥1 的整数，收到 {dim!r}")
    return struct.Struct(_VEC_FMT.format(dim=dim))


def _check_count(value, *, where: str) -> int:
    """一个非负整数读数（字节长度 / 行号 / 节点号）。**`bool` 单独挡**（它是 `int` 的子类）。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{where} 必须是 ≥0 的整数，收到 {type(value).__name__}：{value!r}")
    return value


def _require_entity_key(key, *, where: str) -> EntityKey:
    """`key` 必须是一个 `EntityKey`（不是 `None`、不是元组/字符串）。

    **`None` 先于类型校验**（仓库规矩第 2 条）：它落进 `isinstance` 分支只会得到一句「必须是 EntityKey」，而真正该说的是「没有身份」。`where` 是**口名**：同一个校验被三个口复用，报错里必须还能看出是哪一条路。
    """
    if key is None:
        raise ValueError(f"{where} 的 key 不能是 None")
    if not isinstance(key, EntityKey):
        raise ValueError(
            f"{where} 的 key 必须是 EntityKey，收到 {type(key).__name__}：{key!r}")
    return key


def _check_vector(vector, *, where: str) -> list:
    """向量投影的值：**非空**的 int/float 序列，返回 `float` 列表。

    校验**先于任何写盘**：写到一半才发现第 3 个分量是字符串的话，盘上那两行已经落下了。
    """
    if vector is None:
        raise ValueError(f"{where}不能是 None（要『没有向量』请别调这个入口）")
    if isinstance(vector, (str, bytes, bytearray)) or not isinstance(vector, (list, tuple)):
        raise ValueError(
            f"{where}必须是 list/tuple（一个向量是若干分量），"
            f"收到 {type(vector).__name__}：{vector!r}")
    if not vector:
        raise ValueError(f"{where}是空的：零维向量不是一个向量（dim 至少为 1）")
    out = []
    for index, value in enumerate(vector):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"{where}的第 {index} 个分量是 {type(value).__name__}：{value!r}——"
                f"分量只能是 int/float（`bool` 是 `int` 的子类，静默当 0/1 会让一串"
                f"布尔值看起来像一条向量）")
        out.append(float(value))
    return out


def _as_user_key(value, *, where: str) -> EntityKey:
    """边的一个端点：接受 `EntityKey`（必须是 `user`）或源数据里的 `user_id` 字符串。

    `None` 先判（仓库规矩第 2 条）：它落进类型分支只会得到一句「必须是字符串」，没说清「这里缺的是一个端点」。
    """
    if value is None:
        raise ValueError(f"{where}不能是 None（一条边有两个端点）")
    if isinstance(value, EntityKey):
        if value.kind != "user":
            raise ValueError(
                f"{where}必须是 user（源数据里边段的两端是 `CHAR(32)` 的 `user_id`），"
                f"收到 {value.kind}：{value!r}")
        return value
    if isinstance(value, str):
        return EntityKey("user", value)         # 归一与校验都在 `identity` 那一处
    raise ValueError(
        f"{where}必须是 EntityKey 或 user_id 字符串，收到 {type(value).__name__}：{value!r}")

#: 索引树的 order = 每个结点**最多**多少个键。**它是上限、不是装满目标**：一页装多少由**字节**说了算
#: （`btree_file._page_bytes()` > `PAGE_SIZE` 就分裂），order 只在「键短到一页能塞下比 order 更多条」时兜底。
#: 取 255：真实库条目最省的一棵树每条 26.0 B、一页能装 157 条 ⇒ 留了 1.6 倍余量；再往上提只会抬高删除时的
#: 欠载下界（`BTreeFile._min`）、让合并更容易撑爆两页。⚠️ **不再有「提 order 就必须降键长上限」**（见下段）。
INDEX_ORDER = 255

#: 页头字节数（`btree_file` 里 `kind u8 + n u32 + next_page u64 + n_vals u32`）；写在这里是为了**不用 import 私有名**，测试断言它与真实页头一致。
_PAGE_HEADER_BYTES = 17


def max_key_bytes(order: int) -> int:
    """**假设一页必须塞满 `order` 条**时，键最长多少字节：`K = ⌊(4096 − 17) / order⌋ − 12`（一页 = 页头 + `order` × (u16 键长 + 键 + u16 值数 + u64 值)）。

    ⚠️ **它不再用来卡键长**，只用来**说明为什么不能拿它卡**：一页装多少条由字节决定，「order 条」这个假设不成立——order=255 代进去得 3 B，而真实库最长键 66 B，按它卡会拒掉 83.2% 的索引条目（实测 482,696 / 580,385）。
    """
    return (PAGE_SIZE - _PAGE_HEADER_BYTES - order * (2 + 2 + 8)) // order


#: 索引键的**业务契约上限**（字节，按 `_idx_key` 的 JSON 文本长度量——JSON 比页里的整键更长，所以这是保守上界：
#: JSON ≤ 115 的键落盘一定 ≤ 115 B，而 `17 + 2 + 115 + 2 + 8 = 144 ≤ 4096` ⇒ **永远装得进一页**）。115 是契约、
#: 不随 order 变：真实库最长键 66 B、schema 能造出的最长 67 B；降它才是行为变更（实测 83.2% 的键 > 42 B）。
MAX_INDEX_KEY = 115


# ---------------------------------------------------------------- 版本账（spec-1 §6.2）

#: `versions.log`：**不可重建的事实来源**（行段没有 `seq` 列、`commit.json` 只存 HEAD）⇒ 进 `lengths`、在提交之前写，写入点见 `_before_commit()`。
VERSIONS_LOG = "versions.log"
#: `versions-by-key.tsv`：按 key 的版本反查（**派生索引**，可从 `versions.log` + 行段重建）。
VERSIONS_BY_KEY = "versions-by-key.tsv"

#: `versions.log` 的一条记录：`kind:u8 + seq:u64 + start_row:u32 + n_rows:u32`，**17 B、无文件头**（spec-1 §6.2）；`n_rows` 是**区间宽度**。
_VERSION_REC = struct.Struct("<BQII")

#: `commits.log`：`seq` → 入库时间的追加段，**16 B** `<Qq>` = `seq: u64` + `committed_at: i64`（秒级 epoch），小端、**无文件头**。
#: 进 `lengths`、每次追加后 `_note`、`_recover` 截到 `lengths`；**不可重建** ⇒ 事实来源。只存 epoch 秒（展示层按 `Asia/Shanghai`）。
COMMITS_LOG = "commits.log"
_COMMIT_REC = struct.Struct("<Qq")

#: `versions.log` 的 `kind` 字节（spec-1 §6.2 的表）。**显式常量表**：这份日志没有第二份账可对拍 ⇒ 不许让它跟着
#: `_Kind` 的声明序（`list(_Kind).index()`）漂；`follow` **不写**（没有行段）；**`code` 一旦发布不可重用**。
#: ⚠️ 老实说：它与「跳过 `follow` 再 enumerate」的结果同值 ⇒ 那句断言**抓不到**那种实现，只能挡住不跳 `follow` 的粗写法。
KIND_CODE: dict[str, int] = {
    "user": 1, "question": 2, "answer": 3, "article": 4, "pin": 5, "comment": 6}
#: 码 → 名字（加载 `versions.log` 时用）。**由 `KIND_CODE` 反推，不抄第二份**。
KIND_NAME: dict[int, str] = {code: name for name, code in KIND_CODE.items()}

#: `versions-by-key.tsv` 的列序（一行一个区间）；写侧 `_version_index_line()` 与读侧切分都以它为准——改列序要同时改两处。
_VERSION_INDEX_COLUMNS = ("kind", "key", "start_row", "n_rows", "seq")

#: `str.splitlines()` 认作换行界的字符（含 `\\v` / `\\f` / `\\x1c`–`\\x1e` / `\\x85` / `\\u2028` / `\\u2029`）：出现在 id 里会把一行切成两行；`\\t` 则让一行多出一段。
_LINE_BREAKERS = "\t\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"

#: 「加载时全覆盖校验」的**构造期**版本：`KIND_CODE` 与 `identity.HAS_ROW` 必须一一对应。它**不可判**（要判它得能改
#: `_Kind`）⇒ 不写成 pytest 用例、也不许在用例 docstring 里声称测了；不等就在**模块导入时**炸。
#: ⚠️ 用 `raise` 而不是 `assert`：模块级 `assert` 在 `python -O` 下**会消失**，而这里承诺的正是「导入时就炸」。
_ROW_KIND_NAMES = frozenset(kind.value for kind in HAS_ROW)
if set(KIND_CODE) != _ROW_KIND_NAMES:
    raise RuntimeError(
        f"KIND_CODE 与 identity.HAS_ROW 不一致：{sorted(KIND_CODE)} vs "
        f"{sorted(_ROW_KIND_NAMES)}（spec-1 §6.2 的 KIND_CODE 表 + DECISIONS D-05）")


def _check_committed_rows(value, *, where: str) -> dict:
    """`commit.json.committed_rows` 的形状（spec-1 §3.2 ②/②b）。

    ## 键集**从 `identity.HAS_ROW` 取**，不从 `DEFAULT_SCHEMA` 取：后者只有 5 个 kind（**没有 `comment`**），拿它当键集会让「`comment` 的行数永远不记」这件事**不报错**。

    ## 两种缺省口径**相反**：**缺键 ⇒ 补 0**（纯派生，`versions.log` 的 Σ n_rows 推得出来）；**多出 kind ⇒ 报错**（`follow` 最容易混进来，它会让 Σ 的求和域、`budget // n_kinds` 的分母、`unverified` 的判定三处同时错，而都不报错）。
    """
    if not isinstance(value, dict):
        raise ValueError(
            f"提交点里的 committed_rows 必须是一个对象，收到 {type(value).__name__}"
            f"（{where}）")
    rows = {name: 0 for name in sorted(_ROW_KIND_NAMES)}
    for kind, count in value.items():
        if not isinstance(kind, str) or kind not in _ROW_KIND_NAMES:
            raise ValueError(
                f"提交点里的 committed_rows 多出了 {kind!r}：键集只能是"
                f" {sorted(_ROW_KIND_NAMES)} 这 6 个**有行段**的 kind（`follow` 没有行段、"
                f"没有版本行；混进来会让 Σ n_rows 的求和域与 budget // n_kinds 的分母"
                f"同时错而不报错，spec-1 §3.2 ②b）（{where}）")
        rows[kind] = _check_count(count, where=f"提交点里 committed_rows 的 {kind} 行数")
    return rows


class VersionRecord(NamedTuple):
    """`versions.log` 的一条记录，**按文件顺序**读出来的样子（区间反查用它）。

    `kind` 是**名字**，不是文件里的 u8 码（码是字节契约的一部分，只读口回答的是「哪一种实体」）；`n_rows` 是**宽度**。
    """

    kind: str
    seq: int
    start_row: int
    n_rows: int


@dataclass(frozen=True)
class VersionView:
    """`HISTORY OF <key>` 的**一版**（spec-1 §6.2 的输出形状）。

    摘要 = 前四项（`kind` / `src_id` / `digest` / `n_bytes`）；**正文不在这个对象里**——要正文请用 `read_raw(kind, row_id)`（它是 `AS OF` / `HISTORY` 的机械前提，但**不是公开查询入口、不进 CLI**）。`dead_seq` 是**墓碑状态**（活版 `None`）；`created_at` / `updated_at` 是**应用时间**（payload 里有什么报什么，缺 ⇒ `None`）；`committed_at` 是**入库时间**，**不许**用应用时间顶替。

    字段表写死（不是 `dict`）：加字段会被「字段集相等」的判据逮住，而 `dict` 塞一个新键可以静默通过。
    """

    seq: int
    kind: str
    src_id: object
    digest: str
    n_bytes: int
    dead_seq: int | None
    created_at: str | None
    updated_at: str | None
    committed_at: int | None


class VectorDeadRecord(NamedTuple):
    """`vector_dead.log` 的一条记录（20 B `<IQQ>`），**按文件顺序**读出来的样子。

    `row` 是**向量行号**（不是行段的行号）；`born_seq` / `dead_seq` 是「生在哪一笔 / 死在哪一笔」——死行序号在对拍（`temporality_gaps`）与 `AS OF` 里都要用。
    """

    row: int
    born_seq: int
    dead_seq: int


class _PendingVersion(NamedTuple):
    """本笔要写的版本区间（内存登记；落盘点在 `_before_commit()`）。

    `src_id` 与它的**索引键**一起存：TSV 要 key，而**取它时不许回读行段**——墓碑写在提交之前 ⇒ 同一笔里「同一个身份写两次」时区间首行可能已经打了墓碑 ⇒ 回读得 `{}` ⇒ 静默丢一格索引，且重建侧按同一错误逻辑算，`rebuilt == first` 仍绿。key 在**登记那一刻**算一次（含控制字符校验），写盘路径上不再算第二、第三次。
    """

    kind: str
    seq: int
    start_row: int
    n_rows: int
    src_id: object
    key: str


def _version_index_key(kind: str, src_id) -> str:
    """`versions-by-key.tsv` 的键列：`_sort_key(src_id)` **+ 拒绝破坏 5 列布局的字符**。

    `EntityKey('user', 'a\\tb')` 是**合法身份**，但写进 TSV 会多出一段 ⇒ **下一次开库**报 `CORRUPT ... 实际 6 段`、整库打不开，而报错说的是「列数不对」，病因被埋掉。所以挡在**写侧**、点名是哪个 id；拒绝的字符与 `str.splitlines()` 的换行界同一张表。
    """
    key = _sort_key(src_id, where=f"{kind} 的 src_id")
    bad = sorted(set(key) & set(_LINE_BREAKERS))
    if bad:
        raise ValueError(
            f"{kind} 的 src_id {src_id!r} 的索引键里含控制字符 "
            f"{', '.join(repr(character) for character in bad)}——{VERSIONS_BY_KEY} 是"
            f"**一行 {len(_VERSION_INDEX_COLUMNS)} 段、`\\t` 分隔**的文本，这些字符会让它"
            f"多出一段/多出一行（**下一次开库**才报 `CORRUPT`，而且会说『列数不对』，"
            f"病因被埋掉）。这个 id 不能进库：请换一个 id，或先把它映射到不含控制字符的形态")
    return key


def _version_index_line(kind: str, key: str, start_row: int, n_rows: int, seq: int) -> str:
    """`versions-by-key.tsv` 的一行（**列序定义在 `_VERSION_INDEX_COLUMNS`**）。

    写侧两处（增量写、重建）都走它：这条文本行只该有一份格式实现，否则增量写出与重建会在字段顺序/分隔上分叉。
    """
    return f"{kind}\t{key}\t{start_row}\t{n_rows}\t{seq}\n"


class _VersionLog:
    """`versions.log` 的**列式**读结果：只解包成四列，**不构造 `VersionRecord`**。

    ## 为什么不再逐条物化

    大库 210,074 条时 `struct` 解包本身只占 26 ms，而**构造那 21 万个 `VersionRecord` 要 122 ms**
    ——开库路径真正被读到的只有码、`seq` 与区间，对象本身是「下一次查询」才需要的东西。
    这里用 `np.frombuffer` 一次拿到四列（17 B 与结构化 dtype 逐字节同布局 ⇒ 零拷贝），
    `records()` 是唯一的物化口，由 `version_records()` 第一次调用时调用并缓存整份元组
    ——`row_born_seq()` 是**按行**调用 `version_records()` 的，重建一次就是 O(N²)。

    `__len__` 给的是**记录条数**（不是数组个数）：离线重建与探针脚本拿它当「这个文件有多少条」用。
    """

    __slots__ = ("codes", "seqs", "start_rows", "n_rows")

    def __init__(self, codes, seqs, start_rows, n_rows) -> None:
        self.codes = codes
        self.seqs = seqs
        self.start_rows = start_rows
        self.n_rows = n_rows

    @classmethod
    def empty(cls) -> "_VersionLog":
        """零条记录（文件不存在 / 0 字节 / 提交点是 0）。"""
        import numpy as np
        blank = np.empty(0, dtype=np.uint8)
        return cls(blank, blank, blank, blank)

    def __len__(self) -> int:
        return int(self.codes.shape[0])

    def records(self) -> tuple[VersionRecord, ...]:
        """物化整份 `tuple[VersionRecord, ...]`（**文件顺序**，与改动前逐条解包的顺序相同）。

        `kind` 在这里才由码翻成名字：210,074 次 `KIND_NAME[...]` 放到开库路径上就是白花的时间。
        """
        return tuple(
            VersionRecord(KIND_NAME[code], seq, start_row, n_rows)
            for code, seq, start_row, n_rows in zip(
                self.codes.tolist(), self.seqs.tolist(),
                self.start_rows.tolist(), self.n_rows.tolist()))


def _read_version_log(path, *, committed_size: int | None = None) -> _VersionLog:
    """读 `versions.log`，返回**列式**结果（码 / `seq` / `start_row` / `n_rows` 四个 numpy 数组）。

    解包与校验在这里一次做完，`VersionRecord` 一个都不构造：它们的物化点是
    `MultiModelStore.version_records()` 第一次被调用的时候（见 `_VersionLog`）。

    `committed_size` 给了就**只读提交点里那一段**（与 `_committed_lines` 同一个口径）：读整个文件会让本批已写、还没提交的版本行从读侧看得见；`rebuild_version_index()` 是离线工具，那里给 `None`。文件不存在或 0 字节 ⇒ 空；`n % 17 != 0` ⇒ `Corrupt`；码不在 `KIND_CODE` ⇒ `Corrupt`，并报出**第一条**坏码是第几条（`np.isin` 只回答「有没有坏码」，位置用 `np.flatnonzero` 找回）。
    """
    path = Path(path)
    if not path.is_file():
        return _VersionLog.empty()
    with open(path, "rb") as handle:
        raw = handle.read() if committed_size is None else handle.read(committed_size)
    if not raw:
        return _VersionLog.empty()
    tail = len(raw) % _VERSION_REC.size
    if tail:
        # ⚠️ 不能再写「截断是 `_recover` 的下一步」：抛到这里时 `_recover` 已经跑完、残尾被提交长度保住了 ⇒ 说明
        # **提交点里的长度本身**不是 17 的整数倍（或提交过的字节丢了）。把人指向一个已经做过且无效的动作，比不报错更坏。
        where = ""
        if committed_size is not None:
            if committed_size == len(raw):
                where = (f"提交点里 `lengths[{path.name!r}]` 就是 {committed_size} 字节，"
                         f"它本身不是 {_VERSION_REC.size} 的整数倍——`_recover` 已按这个长度"
                         f"截过（那一步跑完了，不会再来一次）⇒ **问题在提交点，不在尾巴**。")
            else:
                where = (f"提交点里记的是 {committed_size} 字节，盘上只剩 {len(raw)} 字节"
                         f"（提交过的字节丢了）。")
        raise Corrupt(
            f"CORRUPT：{path.name} 读到的 {len(raw)} 字节不是 {_VERSION_REC.size} 的整数倍"
            f"（残尾 {tail} 字节）。{where}{VERSIONS_LOG} **不可重建**（行段没有 `seq` 列、"
            f"提交点只存 HEAD）⇒ 只能从备份/原始数据还原；没有备份的话这本版本账已经不可信，"
            f"只能整库重建")
    import numpy as np
    # 结构化 dtype 与 `_VERSION_REC`（`<BQII`）**逐字节同布局**：numpy 的 structured dtype 默认紧凑
    # （无对齐填充），itemsize 也是 17。下面那句守卫只在有人把两边改漂时才可能触发。
    dtype = np.dtype([("code", "u1"), ("seq", "<u8"),
                      ("start_row", "<u4"), ("n_rows", "<u4")])
    if dtype.itemsize != _VERSION_REC.size:
        raise RuntimeError(
            f"versions.log 的列式 dtype 大小是 {dtype.itemsize} 字节，而 `_VERSION_REC` 是 "
            f"{_VERSION_REC.size} 字节——两者必须逐字节同布局，否则下面读出来的区间会错位")
    view = np.frombuffer(raw, dtype=dtype)
    ok = np.isin(view["code"], np.asarray(sorted(KIND_CODE.values()), dtype=np.uint8))
    if not ok.all():
        number = int(np.flatnonzero(~ok)[0])        # 第一条坏码的位置（与逐条循环「先遇到先报」同序）
        code = int(view["code"][number])
        raise Corrupt(
            f"CORRUPT：{path.name} 第 {number + 1} 条记录的 kind 码 "
            f"{code} 不在 `KIND_CODE` 里（可用：{sorted(KIND_CODE.values())}）——"
            f"码表是显式常量表（DECISIONS D-05），不认识的码只能拒绝、不许猜；"
            f"这条记录要么来自更新的版本，要么被改过")
    return _VersionLog(view["code"], view["seq"], view["start_row"], view["n_rows"])


def _read_commit_log(path, *, committed_size: int, head: int) -> tuple[tuple[int, int], ...]:
    """读 `commits.log` 的**已提交那一段**，返回 `((seq, committed_at), …)`（spec-1 §6.3）。

    `committed_size` **必须显式给**（从 `lengths` 取，缺键给 `0`）：`None` 在这里没有「读整份文件」的语义——这份文件**不可重建**、也没有离线读者；`0` 才是「提交点里还没有它」的正确读法，否则会出现「事务在飞时读出未提交的时间戳」。

    ## `Corrupt` 的四个分支（五个 `raise` 点；都只在提交点或盘上字节被改坏时可达）

    1. **提交长度不是 16 的整数倍** ⇒ `Corrupt`。**不按 `n // 16 * 16` 截**：那会保留提交点之外的记录（统一口径：`_recover` 截到 `lengths`，`n % size` 只用于报错）；
    2. **盘上比提交点短** ⇒ `Corrupt`（提交过的时间戳丢了）；
    3. **`head > 0` 却一条记录都没有** ⇒ `Corrupt`（整份时间戳没了，而它不可重建）；
    4. **`seq` 不严格递增**（重复的号 = 有一笔回滚没把它写下的 16 B 截掉），**或** **`max(seq) != head`** ⇒ `Corrupt`。本文件与 `head` 是**同一数值的两个见证**：以文件为准会让 `head` 静默变旧、下一次写重发一个用过的号；以 `head` 为准去补一行则是凭空造时间。
    """
    path = Path(path)
    size = _COMMIT_REC.size
    raw = b""
    if committed_size > 0 and path.is_file():
        with open(path, "rb") as handle:
            raw = handle.read(committed_size)
    if len(raw) != committed_size:
        raise Corrupt(
            f"CORRUPT：{path.name} 的提交长度是 {committed_size} 字节，盘上只读到 "
            f"{len(raw)} 字节——提交过的入库时间丢了（这份文件**不可重建**：提交时间事后"
            f"推不出来）⇒ 只能从备份还原，或整库从 raw 重建")
    if not raw:
        if head > 0:
            raise Corrupt(
                f"CORRUPT：提交点里 `head` 是 {head}，而 {path.name} 里一条记录都没有——"
                f"本文件与 `head` 是同一数值的两个见证，缺了它之后每一版的入库时间都是空的"
                f"（spec-1 §6.3 判据 5）。要接着用必须从 raw 重建")
        return ()
    tail = len(raw) % size
    if tail:
        raise Corrupt(
            f"CORRUPT：{path.name} 读到的 {len(raw)} 字节不是 {size} 的整数倍"
            f"（残尾 {tail} 字节）——`_recover` 已按提交点里记的长度截过（那一步跑完了，"
            f"不会再来一次）⇒ **问题在提交点，不在尾巴**。本文件是不可重建的事实来源，"
            f"只能从备份还原")
    out = []
    for offset in range(0, len(raw), size):
        seq, at = _COMMIT_REC.unpack_from(raw, offset)
        if out and seq <= out[-1][0]:
            raise Corrupt(
                f"CORRUPT：{path.name} 的 `seq` 必须**严格递增**（spec-1 §6.3 判据 1），"
                f"第 {offset // size + 1} 条是 {seq}、前一条是 {out[-1][0]}——"
                f"重复的号说明有一笔回滚没有把它写下的那 16 B 截掉")
        out.append((seq, at))
    if head > 0 and out[-1][0] != head:
        raise Corrupt(
            f"CORRUPT：{path.name} 里最大的 `seq` 是 {out[-1][0]}，而提交点里的 `head` 是 "
            f"{head}——两者是同一数值的两个见证（spec-1 §6.3 判据 5）。以文件为准会让 "
            f"`head` 静默变旧、下一次写重发一个用过的号；以 `head` 为准补一行则是凭空造"
            f"时间。要接着用必须从 raw 重建")
    return tuple(out)


class _VersionIndex(Mapping):
    """`versions-by-key.tsv` 的**已提交区间表**：校验在开库时跑完，**字典在第一次查询时才建**。

    ## 为什么要拆成两段

    大库 210,074 行有 210,074 个 `(kind, key)` 键。实测那 300 ms 里，切分 + `int()` + 全部校验
    只占 ~75 ms，剩下 ~180 ms 花在**给每个键造一个 list**（`setdefault(…, []).append(…)`）上。
    而开库路径**根本不按 key 查版本账**：`version_records()` / `row_born_seq()` 读的是
    `versions.log`；只有 `HISTORY` / `AS OF` / 审计（`temporality_gaps` / `defects` /
    `staleness`）才要这份索引。所以：

    * **校验留在 `_finish_open()`**——段数不对 / kind 不认识 / 数字列不是整数 / 区间非法，
      照旧在开库时当场 `Corrupt`（`_read_version_index` 在 `_load_versions()` 里跑完）；
    * **建表延迟到第一次访问**（`__getitem__` / `__len__` / `__iter__` / `items()` …），建一次就缓存。

    ## 值为什么仍然是 **list**（不是元组）

    `defects._multi_version()` 与 `staleness.last_write_seqs()` 直接拿 `store._versions_by_key`
    的 `.items()`，靠 `len(intervals) > 1` 数「改过几次」。换成元组或紧凑表示会让「多版本」
    静默变成 0，而那种错不会有任何判据喊出来。`__len__` 的语义也与 `dict` 一致：**键数**。

    `_lines` 是校验时就在手上的**原始行**（字符串本来就已经解码/切好，再存一份解析结果等于把
    开库时间又花回去）；建表时重新切一次是 O(行数)，只在第一次查询时付一次。
    """

    __slots__ = ("_lines", "_table")

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines
        self._table: dict | None = None

    def _built(self) -> dict:
        if self._table is None:
            table: dict = {}
            setdefault = table.setdefault
            # 这些行在 `_read_version_index()` 里**已经全部校验过**（5 段 / kind 认识 / 数字列是整数 /
            # 区间合法）⇒ 这里只建表，不再重复那套检查（重复一遍就是白花 75 ms）。
            for line in self._lines:
                kind, sort_key, raw_start, raw_rows, raw_seq = line.split("\t")
                setdefault((kind, sort_key), []).append(
                    (int(raw_seq), int(raw_start), int(raw_rows)))
            self._table = table
            self._lines = []                # 原始行只为建表留着，建完不留第二份
        return self._table

    def __getitem__(self, key):
        return self._built()[key]

    def __iter__(self):
        return iter(self._built())

    def __len__(self) -> int:
        return len(self._built())

    def get(self, key, default=None):
        return self._built().get(key, default)

    def items(self):
        return self._built().items()

    def keys(self):
        return self._built().keys()

    def values(self):
        return self._built().values()

    def __contains__(self, key) -> bool:
        return key in self._built()

    def __repr__(self) -> str:
        state = "未建表" if self._table is None else f"{len(self._table)} 键"
        return f"<{type(self).__name__} {state}>"


def _read_version_index(lines) -> _VersionIndex:
    """校验 `versions-by-key.tsv` 的**已提交那几行**，返回**惰性建表**的 `(kind, _sort_key(src_id)) → [(seq, start_row, n_rows)]`。

    行由 `_committed_version_index_lines()` 给（「读提交点那一段 + 解码 + 切行 + 丢掉没有换行收尾的末行」都在那一个地方）：这里**不碰盘**，所以不存在「什么算已提交」的第二套口径。切出来段数不对 / 数字列不是整数 / kind 不认识 / **区间不合法**（`start_row < 0` 或 `n_rows < 1`）⇒ 当场 `Corrupt`（开库路径上就是开库时报），消息都带下一步：用 `MultiModelStore.rebuild_version_index(库目录)` 重建，别去改字节。

    这里只做**切分 + `int()` + 校验**，然后把这批**原始行**交给 `_VersionIndex`；建 dict 留给它
    的第一次访问（见那个类的 docstring：21 万次 list 分配占了这条路径的大头，而开库不查这份索引）。
    """
    advice = (f"——它是**派生索引**：改它的字节没有意义，用 "
              f"`MultiModelStore.rebuild_version_index(库目录)` 从 {VERSIONS_LOG} + 行段"
              f"重建（重建结果要连同提交点里的长度一起换上去）；没有可对拍的 "
              f"{VERSIONS_LOG} 时只能从备份还原")
    for number, line in enumerate(lines, 1):
        parts = line.split("\t")
        if len(parts) != len(_VERSION_INDEX_COLUMNS):
            raise Corrupt(
                f"CORRUPT：{VERSIONS_BY_KEY} 第 {number} 行不是 "
                f"{len(_VERSION_INDEX_COLUMNS)} 段"
                f"（{' / '.join(_VERSION_INDEX_COLUMNS)}），实际 {len(parts)} 段："
                f"{line!r}{advice}")
        kind, sort_key, raw_start, raw_rows, raw_seq = parts
        if kind not in KIND_CODE:
            raise Corrupt(
                f"CORRUPT：{VERSIONS_BY_KEY} 第 {number} 行的 kind {kind!r} 不认识"
                f"（可用：{sorted(KIND_CODE)}）{advice}")
        try:
            start_row, n_rows, seq = int(raw_start), int(raw_rows), int(raw_seq)
        except ValueError:
            raise Corrupt(
                f"CORRUPT：{VERSIONS_BY_KEY} 第 {number} 行的数字列不是整数："
                f"{line!r}{advice}") from None
        # **区间不合法 ⇒ 当场拒绝**（派生索引的坏行不许被「宽容」）：`n_rows` 为 0/负会让审计**静默展开 0 行**，
        # 超大值会让审计长循环/炸内存——两类都不报错。上界（`start_row + n_rows <= committed_rows`）由 `temporality_gaps()` 守。
        if start_row < 0 or n_rows < 1:
            raise Corrupt(
                f"CORRUPT：{VERSIONS_BY_KEY} 第 {number} 行的区间不合法："
                f"start_row={start_row}、n_rows={n_rows}（要求 start_row ≥ 0 且 "
                f"n_rows ≥ 1）——n_rows 为 0/负会静默展开 0 行，超大值会让审计"
                f"长循环/炸内存{advice}")
    return _VersionIndex(lines)


def _expand_version_intervals(intervals, *, kind: str, limit: int, where: str,
                              source: str = VERSIONS_BY_KEY) -> dict[int, int]:
    """把一组版本区间展开成 `行号 → born_seq`。**上界校验与查重只有这一份实现**。

    `intervals` 是 `(seq, start_row, n_rows)` 的序列。两个来源（`versions.log` 与 `versions-by-key.tsv`）是**同一份契约**、两个存储，所以展开共用这一处：`temporality_gaps()`（审计，读 TSV）与 `read_at(seq).all_keys()`（读 `versions.log`）。

    ## 两条检查（缺一条都会把「这一行生在哪一版」变成编出来的答案）

    1. **上界**：`start_row + n_rows > limit` ⇒ `Corrupt`（`limit` = 该 kind 的**已提交行数**；TSV 读口查不到这个）。⚠️ **必须在 `range(...)` 之前**：手改一个 `n_rows = 10**9`（长度不变）时先展开再报错就是 **OOM/hang**，一个坏 u32 就能把读口打死。
    2. **查重**：同一行号被两条区间覆盖 ⇒ `Corrupt`。只建 map 不查重 ⇒ 后一条**静默覆盖**前一条。

    「一条区间都没覆盖」**不在这里查**：本函数只回答「覆盖到的行生在哪一版」；单行由 `row_born_seq()` 的第①条守，全表由 `all_keys()` 按提交点行数逐个查表守。
    """
    intervals = list(intervals)
    # **两趟**：先把每一条的上界都验完，再展开任何一条——单趟边验边展开会让「前面几条先扩出去」发生在上界拦住坏区间之前。
    for seq, start_row, n_rows in intervals:
        if start_row + n_rows > limit:
            raise Corrupt(
                f"CORRUPT：{where} 的版本区间 (seq={seq}, start_row={start_row}, "
                f"n_rows={n_rows}) 越过了 {kind} 的已提交行数 {limit}"
                f"（{source} 与提交点不一致）——展开一个越界区间"
                f"只会静默编出走不存在的行/长循环，不许按它执行")
    born: dict[int, int] = {}
    for seq, start_row, n_rows in intervals:
        for row_id in range(start_row, start_row + n_rows):
            if row_id in born:
                raise Corrupt(
                    f"CORRUPT：{where} 的第 {row_id} 行被两条版本区间同时覆盖"
                    f"（{source} 坏了：一条是 seq={seq}、start_row={start_row}、"
                    f"n_rows={n_rows}，另一条已经在表里、seq={born[row_id]}）——"
                    f"一个行号只该被一条区间覆盖，后者静默覆盖前者会让出生序号变成"
                    f"一个编造的答案")
            born[row_id] = seq
    return born


def _row_payload_from_blob(blob: bytes, *, path_name: str, row_id: int) -> dict:
    """行段一行的字节 → 那条 JSON 对象。**解析与报错只有这一份**。

    两个调用点（重建派生索引的 `src_id` 反查、`read_at` 的取数口）都走这里：各写一份 `json.loads` + 各写一句报错，迟早会在「坏载荷怎么报」上分叉。
    """
    try:
        payload = fastjson.loads(blob)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Corrupt(
            f"CORRUPT：{path_name} 第 {row_id} 行的载荷读不懂（{exc}）——行段里每一行都是"
            f"一条 JSON 对象") from exc
    if not isinstance(payload, dict):
        raise Corrupt(
            f"CORRUPT：{path_name} 第 {row_id} 行的载荷不是一个对象"
            f"（{type(payload).__name__}）——行段里每一行都是一条 JSON 对象")
    return payload


def _row_payload_ignoring_tombstones(root, kind: str, row_id: int) -> dict:
    """读行段的一行，**不看墓碑**（墓碑行也照样读出来）。

    只服务 `rebuild_version_index()` 的 `src_id` 反查：重建要回答「这一版属于哪个 key」，而「这一行后来被删了」不改变「它当初是谁写的」。**不能**用 `_row_at()` / `RowSegment.read()`（墓碑行分别返回 `{}` / `None`）⇒ 用 `RowSegment.read_raw()`（越界抛 `IndexError`、载荷原样返回）。⚠️ 取数走**段自己的方法**，不在这里拼 `[u32 长度][载荷]`：那会是与 `row_segment` 分叉的第二份格式常量。
    """
    root = Path(root)
    path = root / f"{kind}{ROW_SUFFIX}"
    if not path.is_file():
        raise Corrupt(
            f"CORRUPT：{VERSIONS_LOG} 里说 {kind} 有一段版本区间，而 {path.name} 不存在"
            f"——两份账对不上（重建 {VERSIONS_BY_KEY} 需要行段）")
    segment = RowSegment(path, create=False)
    try:
        if row_id >= len(segment):
            raise Corrupt(
                f"CORRUPT：{VERSIONS_LOG} 里 {kind} 的区间起点 {row_id} 越过了 "
                f"{path.name} 的段尾（共 {len(segment)} 行）——两份账对不上")
        blob = segment.read_raw(row_id)
    finally:
        segment.close()
    return _row_payload_from_blob(blob, path_name=path.name, row_id=row_id)


#: 七张表里"有行形态"的那五张（`follows` 只有图的投影，见 spec §3.2）。
DEFAULT_SCHEMA: dict[str, tuple[str, ...]] = {
    "user": ("src_id", "name", "headline", "follower_count", "answer_count"),
    "question": ("src_id", "title", "created_at"),
    "answer": ("src_id", "author_id", "question_id", "body_text",
               "voteup_count", "comment_count", "created_at"),
    "article": ("src_id", "author_id", "title", "excerpt", "like_count"),
    "pin": ("src_id", "author_id", "body_text", "like_count"),
}

#: 默认给哪些列建索引。**长文本列刻意不在里面**：正文当键会撑爆结点页。没声明的列照样能 `scan_index`——退回全表扫，结果一样。
DEFAULT_INDEXES: dict[str, tuple[str, ...]] = {
    "user": ("follower_count", "answer_count"),
    "question": ("created_at",),
    "answer": ("author_id", "question_id", "voteup_count", "comment_count", "created_at"),
    "article": ("author_id", "like_count"),
    "pin": ("author_id", "like_count"),
}


def _numeric_endpoint(value) -> bool:
    """这个端点**可能本该是数字**吗（类型族守卫的触发条件）。

    * `int`（非 bool）⇒ 是；
    * `str` 且**整串都是十进制数字**（`100`、`0031`）⇒ 是——CLI 的旗标值一律是字符串，这是「把整数写成字符串」唯一会出现的形态；
    * 别的字符串（作者 hex、ISO 日期、任意文本）⇒ **不是**：它们按文本族照常处理，空结果就是「没有这些文本」。要让「日期串 vs epoch 列」那种错配也报错，得在**查询层**编译期按列类型归一化，不该由存储层去猜一个字符串是什么。
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, str) and bool(value) and value.isdigit()


def _family_of(value, *, where: str) -> str:
    """值属于哪一族：`text` / `int`。**`None`、`bool`、别的类型一律当场报错。**

    `None` 先判（仓库规矩第 2 条）：它不进索引，而它**不是**「排在最前面」的值。`bool` 单独挡：`isinstance(True, int)` 为真，静默当 0/1 会让布尔列与整数列共用一套键而看不出来。
    """
    if value is None:
        raise ValueError(f"{where} 不能是 None（None 不进索引，也不是一个排在最前面的值）")
    if isinstance(value, bool):
        raise ValueError(
            f"{where} 是 True/False；bool 是 int 的子类，静默当 0/1 会让布尔列与整数列"
            f"用同一套索引键而看不出来——要索引它请显式写 0/1")
    if isinstance(value, str):
        return "text"
    if isinstance(value, int):
        return "int"
    raise ValueError(
        f"{where} 的类型 {type(value).__name__} 不能进索引（只认 str 与非负 int）：{value!r}")


def _sort_key(value, *, where: str = "索引值") -> str:
    """索引键里「值」那一段的**保序**字符串形式。

    - 文本 → 原样（字典序就是文本的序）
    - 非负整数 → `f'{位数:03d}{十进制数字}'`：先比位数再比数字，**字典序恰好是数值序**（`9` → `0019` < `10` → `00210` < `100` → `003100`）
    - 负数 → 当场报错。定宽补码没做，而「静默按字典序排」正是计划原文那条错的重演。
    """
    family = _family_of(value, where=where)
    if family == "text":
        return value
    if value < 0:
        raise ValueError(
            f"{where} 是负数 {value}；本轮索引列都是计数与时间戳（非负）——负数的保序编码"
            f"要定宽补码，没做，所以遇到它当场报错：**静默按字典序排会给出一个看不出错的错序**")
    digits = str(value)
    if len(digits) > 999:
        raise ValueError(f"{where} 有 {len(digits)} 位十进制数字，超过 999 位（位数前缀装不下）")
    return f"{len(digits):03d}{digits}"


def _id_part(src_id) -> str:
    """索引键的第三段：`src_id` 的**可逆**字符串形式。

    与第二段（`_sort_key`）**刻意不同**：那一段是保序编码（`1005 → 0041005`），**反推不回 id**；这一段要在扫出来之后原样拼回 `EntityKey`，所以它就是 `str(src_id)`（`EntityKey(kind, str)` 会归一回去）。它只负责同一个列值下的次序（全序即可，不参与范围语义）。
    """
    return str(src_id)


def _idx_key(value, key: EntityKey, *, where: str = "索引键") -> tuple:
    """B+ 树里的一条索引键：`(kind, 值的保序形式, src_id)`。

    **第三个元素必须是 `src_id`**（计划原文只有前两个）：没有它，`scan_index` 只能从「被扫的那一列的值」反推实体，扫数值列时会**静默**把赞同数当回答 id 返回。
    """
    return (key.kind,
            _sort_key(value, where=f"{where}的值"),
            _id_part(key.src_id))


#: 全量扫一棵索引时用的下界键：`("",)` 比任何真实索引键都小（`_idx_key` 给的键是三段、kind 非空），
#: 所以 `BTreeFile.range(_SCAN_EVERY_KEY)` 走的就是**整棵树的叶子链**（`stats()` 数条目走的同一条）。
#: 不传 `("",)` 就只能各自猜一个「够小的」值——猜小了会**静默少扫**，正是 `range()` 那段 docstring 明令不许的事。
_SCAN_EVERY_KEY = ("",)


def _index_file_ready(path) -> bool:
    """这棵索引文件**是不是一棵读得动的树**（0 字节 = 还没有这棵索引）。

    `BTreeFile` 的文件头是**第一条条目写下去的时候**才落的，而统一提交的写路径在**提交之前**就可能创建它——自愈填充必须在新区行落进段**之前**读行段，否则会把刚写下的那一行也算成「已有的行」。所以「崩在提交之前」会在盘上留下一个 0 字节 `.btree`：它**不是半棵树**，而是「还没有这棵索引」——读路径当成没有（退回全表扫，答案一样），写路径重建它。不这样处理，一个刚恢复好的库会**打不开**（0 字节的文件头读不出来）。
    """
    candidate = Path(path)
    return candidate.is_file() and candidate.stat().st_size > 0


# ---------------------------------------------------------------- 多模型查询的数据形状

def _hybrid_int(value, *, where: str, minimum: int) -> int:
    """多模型查询的计数参数（`k` / `min_voteup`）。**`None` 先判**（仓库规矩第 2 条）。"""
    if value is None:
        raise ValueError(f"{where} 不能是 None（它不是一个可以省略的数字）")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where} 必须是整数，收到 {type(value).__name__}：{value!r}")
    if value < minimum:
        raise ValueError(f"{where} 必须 ≥ {minimum}，收到 {value}")
    return value


def _check_hybrid_order(order) -> str:
    """执行顺序。**认不出当场报错**（静默退到 auto 会让"钉死的顺序"变成一句空话）。"""
    if order is None:
        raise ValueError(f"order 不能是 None；可选：{' / '.join(HYBRID_ORDERS)}")
    if not isinstance(order, str) or order not in HYBRID_ORDERS:
        raise ValueError(
            f"未知的执行顺序 order：{order!r}（可选 {' / '.join(HYBRID_ORDERS)}）")
    return order


def _cosine(left, right) -> float:
    """两条向量的余弦相似度（两边各自归一化后点积）。

    **零向量当场报错**：它没有方向，余弦无定义。返回前夹到 `[-1, 1]`——浮点误差会让同方向的两条算出 `1.0000000000000002`，而分数进排序后「谁第一」会随机器不同而不同。
    """
    if len(left) != len(right):
        raise ValueError(
            f"两条向量的维度不一样（{len(left)} vs {len(right)}）——两个向量空间之间"
            f"没有相似度可言")
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm == 0.0 or right_norm == 0.0:
        raise ValueError(
            f"零向量没有方向，余弦相似度无定义（{'查询' if left_norm == 0.0 else '库里这条'}"
            f"向量全是 0）——静默按 0 分处理会让它看起来像『与所有东西都不像』")
    return max(-1.0, min(1.0, dot / math.sqrt(left_norm * right_norm)))


@dataclass(frozen=True)
class HybridPlan:
    """一次多模型查询的**计划**：选了哪条路 + 两种代价 + 候选数 `m` + 翻转点 `m*`。

    报的是**算出来的那两个数**，不是只报一个 `order`：只报结论的实现（写死一条路径）照样能过用例，而改代价常数要能改到 `order` 上（那条用例同时断改之前与改之后**两个具体值**）。

    口径（数字必须连口径一起读）：`m_rows` 是**关系侧候选数**（图 + 范围筛完那些回答的条数），不是「扫了多少行」；`n_live` 是**向量投影里活着的行数**；`crossover_rows` 就是 `m* = (BRUTE_MS_PER_VEC / PRE_MS_PER_VEC) × n_live`（≈ 0.162 × n_live）——`m ≤ m*` 时关系先更便宜。
    """

    order: str
    requested_order: str
    m_rows: int
    n_live: int
    relational_ms: float
    vector_ms: float
    crossover_rows: float
    reason: str


class HybridResult(list):
    """多模型查询的结果：一个 `list`（每一行 = 回答的列 + `score`），另带**这一次的读数**。

    与 `join.JoinResult` / `executor.ExecResult` 同一条纪律：`work` / `plan` 必须是**这一次真的发生了的**那一份，不是「拿同样的参数再算一遍」——两份真值迟早不一致，而不一致的时候**什么都不会报错**。

    `work` 的四个读数（键集合 = `WORK_KEYS`）：

    * `graph_nodes`：图遍历碰到的节点数（起点 + 出邻接里发现的邻居）。没有关注条件 ⇒ 0。
    * `relational_rows`：**这一条路自己**从关系投影读了多少行（一次 `_row_at` 算一次）。
    * `vector_scored`：**真的给几条向量打了分**——打不了分的候选**跳过**（没有向量的、以及**向量全是 0** 的）。`vector_first` 上它**不是** `n_live`：库里只要有一条历史遗留的零向量，两个数就不等。
    * `planning_rows`：为了数出候选数 `m` 而读的行——选路要用 `m`，而 `m` 只有数出来才有。

    **`planning_rows` 的归属是这条判据的关键**：`relational_first` **复用**那次枚举，所以报 `relational_rows = 枚举、planning_rows = 0`；另外两条路要再读一遍自己的，于是 `planning_rows = 枚举`。**同一条路的总取数是 `relational_rows + planning_rows`**，而它在「调用方钉死 order」与「auto 选中同一条路」两种调法下**相同**（多算一遍才是缺陷）。
    """

    def __init__(self, rows, *, plan: HybridPlan, work: dict, k: int) -> None:
        super().__init__(rows)
        #: 这一次的 `HybridPlan`（两条路的代价、候选数、翻转点）。
        self.plan = plan
        #: **真的走了哪条路**（`plan.order` 的转发：调用方最常问的就是它）。
        self.order = plan.order
        #: 调用方钉死的那个 `order`（`"auto"` 表示"是算出来的"）。
        self.requested_order = plan.requested_order
        #: 四个取数读数（口径见类 docstring）。
        self.work = dict(work)
        #: 关系侧候选数 `m`（= `plan.m_rows`）。
        self.candidates = plan.m_rows
        #: 要了 `k` 条。
        self.k = k
        #: 真的给出几条。
        self.returned = len(rows)
        #: 不够 `k` 条（**"库里就这么多"与"选错了路"是两件事**，理由在 `plan.reason` 里）。
        self.exhausted = len(rows) < k
        #: 这次为什么走这条路（中文，与 `plan.reason` 同源）。
        self.reason = plan.reason


# ================================================================ 批里的操作（spec §4.6.1）

class PutOp(NamedTuple):
    """`put_many()` 里的一项：**一个实体及其全部投影**（与 `put` 同形）。

    `vector=None` 只对**没有向量投影的 kind**（`user`）合法——`VECTORIZABLE` 的 kind 少一份投影仍然当场报错（「少写一份就不叫一次提交」，这条语义在批里一个字都不许松）。
    """
    key: EntityKey
    row: dict
    vector: list | None = None
    #: 测试钩子（与 `put(_fail_after=…)` 同义）：写完这个投影、**提交之前**炸掉。
    fail_after: str | None = None


class RowOp(NamedTuple):
    """`put_many()` 里的一项：**只写行投影**（与 `put_row` 同形）。

    裁定①（spec §6.2）的装载路径用它：**没有文本**的实体不欠向量投影，而 `PutOp(vector=None)` 会被 `put` 的校验当场拒掉（那是对的）。
    """
    key: EntityKey
    row: dict
    fail_after: str | None = None


class DeleteOp(NamedTuple):
    """删一个实体（`delete_many` 的批项）：批是一串**操作**，删除也是其中一种，所以「一批一次提交」不用为它另开一条路。"""

    key: "EntityKey"


class EdgeOp(NamedTuple):
    """`put_many()` 里的一项：**一条边**（与 `put_edge` 同形）。

    没有它，「批」只长在实体那条路上，而真库的提交点成本有**两半**（7410 条实体 + 4115 条边）——`O(E×N)` 的现场恰恰在边那条路上。
    """
    relation: str
    src: object
    dst: object
    fail_after: str | None = None


def _recover_from_snapshot_marker(marker: Path) -> str:
    """读快照目录里的 `SNAPSHOT.json`：它必须说「这个目录要用 report 打开」。

    **坏标记不静默放行**：一个读不懂或写错的 `SNAPSHOT.json` 若被当成「没有标记」，缺省的 `truncate` 就会截掉共享 inode 的活库字节——那正是这个标记要防的事。
    """
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(
            f"{SNAPSHOT_MARKER} 读不懂（不是合法 JSON）：{marker}：{exc}") from exc
    if not isinstance(payload, dict) or payload.get("opens_with") != "report":
        raise ValueError(
            f"{SNAPSHOT_MARKER} 的内容不认识：{payload!r}——它必须是一个对象，且 "
            f"opens_with 为 \"report\"（这个标记是快照『只报告、不截断』的机械约束；"
            f"按『没有标记』处理会让缺省的 truncate 截掉活库的字节）")
    return "report"


class _AbsentRowSegment:
    """report 模式下「这个 kind 一行都没有」的替身（**不建文件**）。

    `RowSegment` 必须有一个文件才能构造，而 `_rows_of()` 对缺段用 `create=not p.exists()`——只读一次就把空段**建出来**了，而 report 模式的契约是「一个字节都不写」。只实现读侧那几样（`len` / `offset_of` / `read` / `read_raw` / `death_seq_of` / `is_tombstoned` / `close` / `fsync`）；写侧入口**故意不实现**——走到那里就是 bug，让它 `AttributeError` 比静默写盘好。
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def __len__(self) -> int:
        return 0

    def preload(self) -> None:
        """空段没有可预读的载荷（`all_rows` / `fold` 的统一入口）。"""
        return

    def iter_payloads(self):
        return iter(())

    def _out_of_range(self, row_id) -> IndexError:
        return IndexError(
            f"{self.path.name} 一行都没有（report 模式不建空段）：行号 {row_id!r} 越界")

    def offset_of(self, row_id: int) -> int:
        raise self._out_of_range(row_id)

    def read(self, row_id: int) -> bytes:
        raise self._out_of_range(row_id)

    def read_raw(self, row_id: int) -> bytes:
        raise self._out_of_range(row_id)

    def is_tombstoned(self, row_id: int) -> bool:
        return False

    def death_seq_of(self, row_id: int) -> int | None:
        return None

    def fsync(self) -> None:
        return None

    def close(self) -> None:
        return None


#: `schema.json` 的 `embedding` 段的**六个键**。为什么是六格而不是一个类名：类名相同的实例可以换 `model_name` /
#: `query_instruction`，而只记类名时**盘上一个字节都不变**（同维度、同库、同查询，只换编码侧就能让 top-10 里 3 条
#: 不同）——**类名不是模型身份**。六格各答一句（**缺的写 `null`，不写猜的值**：`None` = 未记录）：
#:
#: * `name`：类名。**既有键，一个字节不改**：开库闸门（`_finish_open`）拿它比对；
#: * `model`：权重身份（`model_name`，如 `BAAI/bge-small-zh-v1.5`）；`dim`：构造时就定下的维数；
#: * `normalize`：出向量前是否做了 L2 归一化（声明优先，没有声明就实测，见 `relational.loader.embedding_identity`）；
#: * `query_instruction`：查询侧的指令前缀（`null` = 没开）；
#: * `query_side`：**声明**的查询侧——`query` = 查询文本走 `embed_query`（由 `embedding.base.embed_queries` 调），
#:   `document` = 这个模型没有 `embed_query`、引擎回退到文档侧。它是**代码路径的声明**，不是数值事实。
#:
#: **老库整段都没有** ⇒ 六格全读成未记录，与「记过、但记的是空」在盘上分得开。
EMBEDDING_IDENTITY_KEYS = ("name", "model", "dim", "normalize",
                           "query_instruction", "query_side")


def _embedding_identity_section(name: str, identity: dict | None) -> dict:
    """`create()` 落进 `schema.json` 的那个 `embedding` 段：**六键永远写全**。

    `identity` 是 `relational.loader.embedding_identity()` 量出来的那一份（可以是 `None`——建库的人只给了类名）。**形状不对当场报错**：多一个不认识的键就说明写入方与这里对「模型身份」的理解已经分叉，静默丢掉它等于让那一格从此不存在。
    """
    if identity is not None and not isinstance(identity, dict):
        raise ValueError(
            f"embedding_identity 必须是 dict（六个键：{', '.join(EMBEDDING_IDENTITY_KEYS)}），"
            f"收到 {type(identity).__name__}：{identity!r}")
    given = {} if identity is None else dict(identity)
    unknown = sorted(set(given) - set(EMBEDDING_IDENTITY_KEYS))
    if unknown:
        raise ValueError(
            f"embedding_identity 里有不认识的键：{', '.join(unknown)}——"
            f"`schema.json` 的 embedding 段只认 {', '.join(EMBEDDING_IDENTITY_KEYS)}；"
            f"多写一格会让读的人以为那一格有定义，而没有任何东西会读它")
    section = {"name": str(name)}
    section.update(given)
    section["name"] = str(name)                 # 类名以**盘上这道闸要的那个数**为准
    return {key: section.get(key) for key in EMBEDDING_IDENTITY_KEYS}


class MultiModelStore:
    """关系投影：一个 kind 一张行段 + 每列一个 B+ 树索引。

    `__init__` **不要求库已经建好**：目录里没有 schema.json 就是一个「还没 create 的空目录」，此时任何需要 schema 的动作都会**当场报错**（不是静默当成空库）。
    """

    def __init__(self, path, *, order: int = INDEX_ORDER,
                 verify_on_open: bool = False, embedding=None,
                 recover: str = "truncate") -> None:
        self._check_open_args(order, verify_on_open, recover, embedding)
        #: 查询文本 → 向量（`hybrid(text=…)` 用）。**可选**：不给就只能走 `vector=`。库不记录「哪个模型建的这个库」——那件事该由库的元信息说。
        self.embedding = embedding
        self.order = order
        #: **恢复模式**（spec-1 §13）：`truncate`（缺省）= 开库时按提交点截掉孤儿尾巴；`report` = 只把「会截掉多少」
        #: 写进 `recovered_tails`、**一个字节都不写**（并禁用全部写入口）。快照目录里的 `SNAPSHOT.json` 会把它**强制**成
        #: `report`——读回的是**实际生效**的那个模式，不是形参原值。
        self.recover = recover
        #: 索引键的长度上限：**业务契约** `MAX_INDEX_KEY`（**不随 order 变**）。按字节分裂保证任何 ≤ 上限的键都装得进一页。
        self.key_limit = MAX_INDEX_KEY
        self.path = Path(path)
        self._open_recover_mode()
        self._open_lock_state()
        self._open_segment_state()
        self._open_pending_state()
        self._open_cache_state()
        self._open_metadata_state()
        # **开库点：`mkdir` 之后、任何读盘之前。** 例外：一个**还没有 `schema.json`** 的目录还不是库——此时不取锁，
        # 否则一条只读诊断命令（`mm-history --store <空目录>`）会在用户目录里留下一个 `LOCK`，而「读命令不许写盘」
        # 是递归快照判据。第一笔 `create()` 才把它变成库。⚠️ **判定会再做一次**（`_finish_open`）：两句之间另一个
        # 进程可能刚好把目录建成库（`_load_commit` / `_recover` 是无条件执行的，只缓存这里的布尔值不够）。
        #
        # ⚠️ **report 模式不取锁**：取锁会写下 `LOCK` 的持有者记录，那也是写盘。它只读、且要能诊断一个**正被写进程
        # 占着**的库（那种时候取锁只会得到 `Busy`、什么都读不到）；排他性由写路径的 `_begin()` 与写入口拒绝保证。
        if self.recover != "report" and (self.path / "schema.json").is_file():
            self._acquire_lock()
        try:
            self._finish_open(verify_on_open, embedding)
        except BaseException:
            # 构造失败**必须显式放锁**：不能指望 GC（异常对象被引用住时句柄不会在可预期的时间点回收）——那会让一次错误把目录锁死。
            self._txn_lock = False
            self._lock.release_all()
            raise

    def _check_open_args(self, order, verify_on_open, recover, embedding) -> None:
        if isinstance(order, bool) or not isinstance(order, int):
            raise ValueError(f"order 必须是整数，收到 {type(order).__name__}：{order!r}")
        if order < 3:
            raise ValueError(f"order 至少为 3，收到 {order!r}（再小就不是树了）")
        if not isinstance(verify_on_open, bool):
            raise ValueError(
                f"verify_on_open 必须是 True/False，收到 {type(verify_on_open).__name__}："
                f"{verify_on_open!r}——它不是一个『要验几条』那种参数")
        # **模式拼错不许静默退回缺省**：退回 `truncate` 就等于把「只报告」悄悄变成「真的截」，而截的是盘上的字节。
        if not isinstance(recover, str) or recover not in ("truncate", "report"):
            raise ValueError(
                f"recover 只能是 \"truncate\"（缺省：按提交点截断孤儿尾巴）或 "
                f"\"report\"（只报告、一个字节都不写），收到 {recover!r}"
                f"（{type(recover).__name__}）")
        if embedding is not None and not callable(getattr(embedding, "embed", None)):
            raise ValueError(
                f"embedding 必须有一个可调用的 `embed(texts)`，收到 "
                f"{type(embedding).__name__}：{embedding!r}——`hybrid(text=…)` 那条路"
                f"要靠它把查询文本变成向量，而**猜一个模型**等于换一个向量空间"
                f"（分数会全变而不报错）")

    def _open_recover_mode(self) -> None:
        # **`SNAPSHOT.json` 是机械约束，不是口头约定**：只写在 docstring 里的话，调用方忘了传 `recover='report'` 时缺省的
        # truncate 会**截掉共享 inode 的活库字节**。见到标记就强制 report，不看调用方给了什么。
        marker = self.path / SNAPSHOT_MARKER
        if marker.is_file():
            self.recover = _recover_from_snapshot_marker(marker)
        if self.recover == "report":
            # report 模式**不替你造目录**：`mkdir` 本身就是一次写盘（递归字节判据）。
            if not self.path.is_dir():
                raise FileNotFoundError(
                    f"库目录不存在：{self.path}——`recover=\"report\"` 是只读诊断模式，"
                    f"它**不会**替你建一个空目录（建目录也是写盘）")
        else:
            self.path.mkdir(parents=True, exist_ok=True)

    def _open_lock_state(self) -> None:
        #: 目录锁（spec-1 §10.2）：**打开已有库时长持**（两进程同时开 ⇒ 后到者 `BUSY`）；`_recover` / `_begin` /
        #: `_commit_atomically` 各自再进出一次（可重入：只加计数、不碰内核）。**还没有 `schema.json` 的目录不取锁**。
        self._lock = DataDirLock(self.path)
        #: 是否有一个写事务窗口开着（`_begin` 置真，提交/回滚置假）。有它才敢在提交/回滚里 `release()`：直接看
        #: `_lock.depth` 的话，多调一次就会把**开库那次长持**误放掉。
        self._txn_lock = False
        #: 取数动作的计数（一次 `_row_at` 加一）。**给判据用的，不是优化**。
        self.row_reads = 0

    def _open_segment_state(self) -> None:
        self._rows: dict[str, RowSegment] = {}
        #: `read_at(seq)` 视图用的**只读**段句柄（`kind → RowSegment | None`）。与 `_rows` 分开：这份只服务 `AS OF`
        #: （**`create=False`**，绝不 unlink `.del`），而且**每个 kind 只开一次**——否则连查 N 行就是 N 次重开 + `_scan()`。
        #: `None` = 这个 kind 没有段文件（那也是一个答案）。生命周期归 store：`close()` 关、`_forget_read_caches()` 丢。
        self._as_of_rows: dict[str, RowSegment | None] = {}
        #: `read_at(seq)` 视图用的 `kind → {行号: born_seq}` 表（**每 kind 只展开一次**）。`get_row()` **不许**逐行调
        #: `row_born_seq()`（那是 O(版本记录数)/行 ⇒ AS OF 点查退化成 O(N×R)）；`all_keys()` 与它共用这张表。与
        #: `_as_of_rows` **同一个失效点**：两者描述的是同一个提交点，分开清就会一半新一半旧。
        self._as_of_born: dict[str, dict[int, int]] = {}
        #: `close()` 之后 `AS OF` 视图拒绝服务（**只为这一条**加的）：否则关闭之后再查视图会重新打开段句柄、而且再没人关
        #: （Windows 上会挡住删目录）。
        self._closed = False
        self._index: dict[tuple[str, str], BTreeFile] = {}
        self._columns: dict[str, tuple[str, ...]] = {}
        #: 行段载荷的编码。**空目录（还没 create）与老库都是 `json`**；
        #: `_load()` 会把 `schema.json` 里那个键读回来（缺键 = json）。
        self.row_encoding: str = ROW_ENCODING_JSON
        self._indexed: dict[str, tuple[str, ...]] = {}
        #: 由调用方接上来的投影（向量/图…）。行投影是内置的，不在这里。
        self._projections: list[Projection] = []
        #: 接上来的图段（`attach_graph_segment`）。派生结构与事实来源的对拍在这一层。
        self._graphs: list[tuple[str, object]] = []
        #: 本库**自己的**边段（`put_edge` 建的），关系名 → `GraphSegment`。
        self._graph_segs: dict[str, GraphSegment] = {}
        #: `verify_on_open=True` 时打开库跑出来的报告（没要求过就是 `None`）。
        self.opened_verify: VerifyReport | None = None

    def _open_pending_state(self) -> None:
        #: **本次写事务**还没提交的长度/维度/死行/节点号（空字典 = 没有事务在飞）。
        self._pending: dict[str, int] = {}
        #: **本笔提交用掉的那个 `seq`**（`_begin` 取、`_commit_atomically` 记成 `head`）。整笔共用一个号；`None` = 没有
        #: 事务在飞。**它不在 `_pending` 字典里**：那个字典按文件名记长度，而这个数是「这一笔提交的坐标」。
        self._pending_seq: int | None = None
        self._pending_dim: int | None = None
        self._pending_dead: set[int] = set()
        self._pending_nodes: int | None = None
        #: **本批**已分配、还没提交的节点号。`_node_for` **先查它**：只看缓存会给同一个身份分配第二个号，而**节点号是身份、
        #: 重复即损坏**（`_node_map` 自己就会把「出现了两次」报成 problems）。它**只服务分配**——`node_of` 的口径仍是
        #: 「还没提交 ⇒ None」。
        self._pending_node_keys: dict[EntityKey, int] = {}
        #: **本批**已追加、还没提交的向量行：`(身份, 行号)`，行号在**追加那一刻**定下来。与上面那个相反，它**必须对读侧
        #: 可见**：`_append_vector` 在追加**之前**要读它才知道「原来那一行」是谁；看不见的话，同一身份在一批里写两次时
        #: 第二次找不到旧行 ⇒ 不记死它 ⇒ **提交之后这个身份在向量投影里有两行活行**（违反 I-MODEL）。
        self._pending_vector_rows: list[tuple[EntityKey, int]] = []
        #: **本批**已追加、还没提交的行号：`身份 → [行号, …]`。第三个投影上的同一个洞：主键索引是**提交之后**才写的，
        #: 所以 `_row_ids_of` 走索引时看不见本批刚追加的行 ⇒ 同一身份在一批里写两次会留下**两行活行**。
        self._pending_row_ids: dict[EntityKey, list[int]] = {}
        #: **本笔**登记、还没提交的版本区间。**提交与回滚两处都清**——只清一处会让下一笔把已回滚的版本行写进事实来源
        #: （`verify()` 不看 `versions.log` ⇒ 绿着错）。`n_rows` 是**区间宽度**，一个行号只该被一条区间覆盖。
        self._pending_versions: list[_PendingVersion] = []

    def _open_cache_state(self) -> None:
        #: 已提交的 `versions.log` 的**列式**读结果（码 / seq / 区间四列 numpy 数组，**不含** `VersionRecord`）。
        #: `None` = 还没读/已失效 ⇒ 下一次读**按当时的提交点重读**（只在 `_forget_read_caches()` 里置空）。
        self._version_log: _VersionLog | None = None
        #: 已提交的 `versions.log` 记录**物化结果**（按文件顺序）。`None` = 还没物化 ⇒ `version_records()`
        #: 第一次调用时由 `_version_log.records()` 一次建好并缓存（按行读它的调用方不许触发重建）。
        self._versions: tuple[VersionRecord, ...] | None = None
        #: 已提交的 `versions-by-key.tsv` 索引（**惰性建表**：开库只校验，第一次按 key 查时才建 dict）。
        #: 与 `_versions` 同生共死（`None` = 待重读）。
        self._versions_by_key: _VersionIndex | None = None
        #: 已提交的 `commits.log` 记录：`{seq: committed_at}`。**存 `dict` 而不是元组**：唯一使用者要按号查（调用次数与
        #: 结果行数同阶）⇒ 元组会让下游退化成 O(N²)。`None` = 待重读，只在 `_forget_read_caches()` 里置空。
        self._commits: dict[int, int] | None = None
        #: 打开库时**丢弃**的孤儿尾巴（文件名, 字节数）与**短于提交点**的文件。
        self.recovered_tails: list[tuple[str, int]] = []
        self.recovered_short: list[tuple[str, int]] = []
        #: 段对象被丢掉之后要放回去的**进程内墓碑**，形状是 `kind → {行号: death_seq}`（**不是集合**）：集合在「丢段 →
        #: 重开段」这条路上会把 `death_seq` 静默丢掉，而 `delete_many` 之后最常走的正是这条路。
        self._row_tombstones: dict[str, dict[int, int]] = {}
        #: 盘上有、但没在 `EDGE_KINDS` 里注册的关系段（`<名字>.edges`）——**报出来**，不静默地当成「这个库没有图」。
        self.unregistered_edges: list[str] = []
        #: `vectors.ids` **已提交**的解析结果：一行一条记录（`dict`）。**唯一一份**——`_committed_vector_ids()` 从它派生，
        #: `None` = 还没读/已失效 ⇒ 下一次读按当时的提交点重读。**提交成功之后不整份丢**：本笔追加的那几行由
        #: `_restore_read_caches_after_commit()` 用 `list.append` 接上（退化时仍整份丢，见 `_forget_read_caches()`）。
        self._vector_ids: list[dict] | None = None
        #: `_vector_ids` 的**派生副本**：`EntityKey` 列表（行号 = 下标）。`_committed_vector_ids()` 原来每次调用都
        #: 重建这一整份列表（大库 82,719 条 ⇒ 实测 0.81 s / 次），而它在 `vector_live_rows()`、`_committed_vector_live_rows()`、
        #: `_all_vector_ids()` 里都要用一遍。与 `_vector_ids` **同生共死**——两处一起丢（`_forget_read_caches()`），
        #: 提交成功之后也两处一起追加（`_restore_read_caches_after_commit()`）：只动一个会让「行号」与「身份」错开一格。
        self._vector_keys: list[EntityKey] | None = None
        #: `vector_dead.log` **已提交**那一段的死行号集合。**提交成功之后仍然整份丢**（重读便宜：每死一行 20 B、只读提交点
        #: 那一段，大库今天的文件 40 B / 实测 0.2 ms）⇒ 它**不再与 `_vector_ids` 同生共死**，别照旧把两者绑成一对。
        self._vector_dead: set[int] | None = None
        #: `vector_live_rows()` 的缓存。**维护点三处**：`_append_vector()`（换行，就地写新行号）、`delete_many()`（删行，
        #: 就地 `del`）、`_forget_read_caches()`（回滚/退化：整份置空）。提交成功之后**保留**它（本笔的换/删已经在写路径上
        #: 落过），再由 `_restore_read_caches_after_commit()` 按行号幂等复核一遍。
        self._vector_live: dict | None = None
        #: 向量文件的**常驻读句柄**（单条读仍走它：`get_vector` / `_score_pairs_serial` 的每次 `open()`
        #: 比要读的那 `dim*4` 字节还贵；整批打分已改走 memmap，不再经过这里）。
        self._vector_fh = None
        #: `column_statistics()` 的缓存。**失效点**：`_forget_read_caches()`（与另外几个读侧缓存同一处，提交成功之后
        #: **不**走增量：它是**估计**用的、不是事实来源 ⇒ 粒度是「两次失效点之间」）。
        self._stats = None
        #: `nodes.map` 的两张表（`_node_map()` 的缓存）。**提交成功之后不整份丢**：`_restore_read_caches_after_commit()`
        #: 把本笔新分配的那些号**就地**补进两张 dict（`_NodeMap` 是 frozen，但里面两张 dict 可以就地改；不做整表拷贝——
        #: 拷贝是 O(N)，与整份重建同一量级）。退化时仍整份丢并重读（回滚就什么都不补）。
        self._nodes: _NodeMap | None = None
        #: 行段**形状门**已经验过的提交点：`kind → (提交长度, committed_rows)`。门在 `get_row()` 的**每行**上都要过一遍，
        #: 而它每次要付 `is_file()` + `stat()` 两次系统调用（小库 13,910 行实测 2.15 s / 0.15 ms 每行——Windows 上
        #: 一次 `stat` 约 0.08 ms）。键里带着提交点那两个数 ⇒ **提交前进 / 段长度变了就自动失效**；`_forget_read_caches()`
        #: 里再清一次（回滚会截短段文件、换段对象）。它只缓存「**验过、通过了**」这一件事：坏库仍然在**第一次**读到时报
        #: `Corrupt`，之后不再重复付费。
        self._shape_ok: dict[str, tuple[int, int]] = {}
        #: 可见性读数（`live_rows()` / `read_committed()`）**复用**的只读段句柄：`kind → RowSegment`。
        #: **不进 `self._rows`**（有意的，理由见 `_row_segment_for_visibility`：一进那里 `get_row()` 就会多做行数门）。
        #: 与 `_rows` 同一套失效纪律：`_forget_read_caches()`（提交/回滚）与 `close()` 里关掉并清空。
        self._vis_rows: dict[str, RowSegment] = {}

    def _open_metadata_state(self) -> None:
        #: 盘上记的「这个库是哪个模型建的」。**必须先于 `_load` 赋值**：老库没有这一段，读到 0 条记录时这个属性也得在
        #: （否则 `AttributeError` 会盖住真正的报错）。
        self.embedding_recorded: str | None = None
        #: `schema.json` 的 `embedding` 段**原样**（只读副本由 `embedding_identity` property 给出）。不是第二份状态：
        #: `embedding_recorded` 就是这一段的 `name` 那一格。`{}` = 老库 ⇒ 六格全是未记录。
        self._embedding_section: dict = {}
        #: 「每个 kind 的哪一列是向量文本来源」。**必须先于 `_load` 赋值**（老库没有这一段，而校验路径要读它）。空字典
        #: 不是「什么都没记」，是「**一条口径都不知道**」——见 `create` 的 docstring。
        self.vector_text: dict[str, str] = {}

    def _finish_open(self, verify_on_open: bool, embedding) -> None:
        """`__init__` 里**要读盘的那一半**（进到这里时目录锁**按第一次判定**已拿着）。拆成独立方法只为让「构造失败 ⇒ 放锁」包住整个读盘区。

        ⚠️ **`schema.json` 的判定在这里必须再做一次，而且判真时立刻补锁**：第一次判定之后、本方法读盘之前，另一个进程可能刚好把目录建成库。不补锁的话接下来 `_load` / `_load_commit` / `_recover` 全是**无锁读**，而且这个实例从此没有「开库长持」——首笔 `put` 的 `_begin` 只叠 1 层、`_commit_atomically` 就把它放掉 ⇒ **第三个进程能与它同开**。
        """
        meta = self.path / "schema.json"
        if meta.is_file():
            if self.recover != "report" and not self._lock.held:
                # 竞态补偿：判定说「是库」就必须**先持锁再读**。report 模式**故意不取锁**（它只读，取锁会写下 `LOCK`
                # 的持有者记录，破坏「开库前后逐文件字节相同」）。
                self._acquire_lock()
            self._load(meta)
        # **校验放在 `_load` 之后、`_load_commit` 之前**：`meta` 到这里才有，而这个位置也让它读得到 `_load` 刚填好的 `embedding_recorded`。
        if (embedding is not None and self.embedding_recorded is not None
                and type(embedding).__name__ != self.embedding_recorded):
            raise ValueError(
                f"这个库是用 {self.embedding_recorded} 建的，这次给的是 "
                f"{type(embedding).__name__}——两个模型的向量**不在同一个空间**里，"
                f"分数会全变而不报错。要用后者请另建一个库"
                f"（spec §1.2：一个库一份身份）")
        self._committed = self._load_commit()
        self._recover()
        # **死行表在 `_recover()` 之后读**：`_recover` 先按 `lengths` 把提交点之外的字节截掉，这里读到的就是「已提交那一段」。
        # **顺序本身不是不变量**：承重的是**读侧按 `lengths` 切片**——单独把这一句挪到 `_recover()` 之前是**等价变异**
        # （未提交的尾巴本来就读不进来）。真正会红的是「**早加载 + 读整份文件**」那个组合。别把顺序当成不变量、也别为它加结构断言。
        self._load_vector_dead()
        # **版本账的读侧保护是「按 `lengths` 切片」，不是这个顺序**：`_load_versions()` 只读提交点里记的那一段，所以崩在
        # 提交前留下的 17 B 尾巴本来就读不进来。把它排在这里只是**防御性顺序**（挪到 `_recover()` 之前是等价变异），别当不变量。
        self._load_versions()
        # **`commits.log` 的加载点与 `_load_versions()` 同一处**：它同样只读提交点里记的那一段（缺键给 0），崩在提交前留下
        # 的 16 B 尾巴读不进来；`n % 16 != 0` / `max(seq) != head` 在这里当场 `Corrupt`——开库就报，不是用例级。
        self._load_commits()
        # **`vectors.ids` 的记录契约在开库时查一次**（spec-1 §4.2）：`born_seq` 是必有键、键集全库一致。**不能只挂在惰性
        # 缓存上**：开库路径根本不读 ids，于是「某行缺 `born_seq`」的库会开得开、而缺的键在第一次读向量时才被静默当成 0。
        if (self.path / VECTOR_IDS).is_file():
            self._check_vector_ids(self._committed_lines(self.path / VECTOR_IDS))
        self._load_edge_segments()
        self._sync_providers()
        if verify_on_open and self._columns:
            # 打开时校验是 spec §6 的第 2 条用处。**没建库的空目录不跑**：那时没有「该有哪些投影」这回事，跑出来的空报告
            # 会被读成「验过了、没问题」。
            self.opened_verify = self.verify()

    # ------------------------------------------------------------ 生命周期

    def create(self, schema: dict[str, tuple[str, ...]] | None = None,
               indexes: dict[str, tuple[str, ...]] | None = None, *,
               embedding_name: str | None = None,
               embedding_identity: dict | None = None,
               vector_text: dict[str, str] | None = None,
               row_encoding: str = ROW_ENCODING_JSON) -> None:
        """建库。`schema` 是 `kind → 列元组`，不给就用实测的那几张表；`indexes` 是 `kind → 要建索引的列`，不给就用 `DEFAULT_INDEXES`（**给了自定义 `schema` 时默认一个二级索引都不建**：`DEFAULT_INDEXES` 是照着默认 schema 写的，硬套过去会对着另一套表声明索引）。

        **已经建过的库不许再 create**：静默重写 schema.json 会把「这张表有哪些列」换成另一套，而行段里躺着的还是旧列的行——那种不一致只在读某一列时才现形。

        `embedding_name` 把**建库的那个模型**记进 `schema.json`（类名，如 `HashingEmbedding`）。它挡的是**同维度、不同模型**这唯一的漏网情形：维度不同由 `_check_vector_dim` 在写第一条向量与 `verify()` 里管，而「128 维的 hash 库配 128 维的别的模型」维度全对、名次全是噪声、全程不报错。`None` = 建库时没说是谁——**老库是常态，不是错**（`cli.py:82` 那条裁定：这种错必须在**开库时**报出来，这里负责把它记下来）。

        `vector_text` 把**每个 kind 的哪一个列是它的向量文本来源**记进 `schema.json`（如 `{'answer': 'body_text'}`），是「裁定①」的另一半：「可向量化」**按实体判、不按 kind 判**——没有文本的实体不欠向量投影，`verify()` 不该报它缺 `vector`；而校验器要判「这条实体有没有文本」必须知道**哪一列**是文本，那件事只有写入方（`relational.loader` 的 `MM_VECTOR_TEXT`）知道，跨进程又只能从盘上读。

        `vector_text` **不给（或空字典）就一个字都不写**：**老库**与「记过、但记的是空」在盘上要分得开。代价是**老库上校验器不知道怎么放行**——那时它退回「可向量化的实体都要有向量行」，而装载器真的要跳过一条没有文本的实体时**当场报错**（见 `loader.load_all_multimodel`），不让「写侧按 A 判、校验侧按 B 放行」落地。

        `embedding_identity` 是**模型身份的六键**：给了 `embedding_name` 就一起写进 `embedding` 段，缺的格写 `null`（= 未记录，**不写猜的值**）。六键的**量法只有一处**（`relational.loader.embedding_identity()`，它手上才有模型实例），这里只负责写——schema.json 建库后冻结，没有第二个合法时机。多一个不认识的键**当场报错**。
        """
        self._refuse_write("建库（`create`）")
        columns, declared, text_sources = self._create_checked_schema(
            schema, indexes, vector_text)
        # **取锁挪到全部校验之后**（缺列 / 坏索引 / 坏 `vector_text` 都是**用户错误**）：在它们之前取锁，会让「还不是库」
        # 的目录被锁到 `close()`，另一个进程 `create()` 只会拿到一句误导性的 `Busy`。打开已有库时锁已经拿着 ⇒ 空操作。
        if not self._lock.held:
            self._acquire_lock()
        meta = self.path / "schema.json"
        if meta.is_file():
            raise ValueError(
                f"这个库已经建过了（{meta} 在）：create 会静默换掉整张表的列定义，"
                f"而行段里躺着的还是旧列的行——要重建请先自己删掉 schema.json 与段文件")
        self._create_write_schema(meta, columns, declared, embedding_name,
                                  embedding_identity, text_sources,
                                  row_encoding=row_encoding)
        self._create_commit_point()

    def _create_checked_schema(self, schema, indexes,
                               vector_text) -> tuple[dict, dict, dict]:
        columns = {kind: tuple(cols) for kind, cols in (schema or DEFAULT_SCHEMA).items()}
        if indexes is None:
            # `DEFAULT_INDEXES` 是**照着默认 schema 写的**，硬套到自定义 schema 上会对着别的表声明索引。
            declared = {} if schema is not None else dict(DEFAULT_INDEXES)
        else:
            declared = {kind: tuple(cols) for kind, cols in indexes.items()}
        for kind, cols in columns.items():
            if PK_COLUMN not in cols:
                raise ValueError(
                    f"{kind} 的列里没有 {PK_COLUMN!r}——身份就是主键，行段里每一行都要带着它"
                    f"（否则索引坏了重建不出来）；收到：{cols}")
        for kind, cols in declared.items():
            if kind not in columns:
                raise ValueError(f"给 {kind!r} 声明了索引，但 schema 里没有这张表")
            for column in cols:
                if column not in columns[kind]:
                    raise ValueError(f"{kind} 没有 {column!r} 这一列，不能给它建索引")
                if column == PK_COLUMN:
                    raise ValueError(
                        f"{PK_COLUMN} 是主键索引，**无条件维护**，不用（也不该）声明")
        # 向量文本来源的**形状**校验也在写盘之前：写到一半才发现列名打错，schema.json 里就留下一个指向不存在那一列的口径，
        # 而它读起来只是「这条实体没有文本」——一个静默的错答案。
        text_sources = {} if vector_text is None else {
            str(kind): str(column) for kind, column in vector_text.items()}
        for kind, column in text_sources.items():
            if kind not in columns:
                raise ValueError(
                    f"给 {kind!r} 声明了向量文本列，但 schema 里没有这张表"
                    f"（现有：{', '.join(columns)}）")
            if column not in columns[kind]:
                raise ValueError(
                    f"{kind} 没有 {column!r} 这一列，不能拿它当向量文本来源"
                    f"（{kind} 的列是：{', '.join(columns[kind])}）")
        return columns, declared, text_sources

    def _create_write_schema(self, meta, columns, declared, embedding_name,
                             embedding_identity, text_sources,
                             row_encoding=ROW_ENCODING_JSON) -> None:
        #: 记下**建库的那个模型**（类名，不是实例：「这个实例是哪个类」是开库那一刻唯一能与盘上对上的东西）。
        #: `None` = 建库时没说是谁（老库 / 只放向量不放文本的库）。
        self.embedding_recorded: str | None = (
            None if embedding_name is None else str(embedding_name))
        #: 六键的**唯一一次写入点**：给了类名就写全六格（量不到的格写 `None` = 未记录），没给就一个字都不写。量法在
        #: `relational.loader.embedding_identity()`（它手上才有实例）；这里是**写入方**，不做第二次量取。
        self._embedding_section: dict = (
            {} if self.embedding_recorded is None
            else _embedding_identity_section(self.embedding_recorded,
                                             embedding_identity))
        payload = {"columns": {k: list(v) for k, v in columns.items()},
                   "indexed": {k: list(v) for k, v in declared.items()}}
        # 行段载荷的编码：**缺省（`json`）一个字都不写**——现有 16 个 store 快照与残尾期望
        # 全部按"没有这个键"录的，写上去哪怕值相同也会让快照字节变。
        if row_encoding != ROW_ENCODING_JSON:
            payload["row_encoding"] = row_encoding
        self.row_encoding = row_encoding
        if self.embedding_recorded is not None:
            # **没记录就一个字都不写**：写一个 `{'name': null}` 会让「老库」与「记过、但记的是空」在盘上长得一样。
            payload["embedding"] = dict(self._embedding_section)
        if text_sources:
            # 同上：**空字典不写**。`self.vector_text` 是这次装载与以后每一次校验共用的那一份口径。
            payload["vector_text"] = dict(text_sources)
        meta.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        self._columns = columns
        self._indexed = declared
        self.vector_text = dict(text_sources)

    def _create_commit_point(self) -> None:
        # 建库的同一刻落一个**空提交点**：从这一刻起，「盘上有字节」与「字节被提交过」是两件事——没有这一步，一个建完库、
        # 写到一半崩掉的目录会被下次打开当成「认账的老库」，半条实体就悄悄变成全的。
        #
        # **v2 多出来的两格读数在 `_write_commit(` 之前备好**，而且**先构造、再赋值**：`committed = replace(...)` →
        # `_write_commit(committed)` → `self._committed = committed`（`_write_commit()` 抛异常时内存里那份不能已经「看起来
        # 提交过了」）。⚠️ 写调用 + 赋值 + `_sync_providers()` 三行是 `A_CREATE_COMMIT` 的锚点
        # （`mutation_line5_task9_unified_commit.py`），改形状必须同步改那条锚点——**不要**为了迁就锚点把赋值挪回写之前。
        # `committed_rows` 的六个键**从 `identity.HAS_ROW` 取**，**不从 `DEFAULT_SCHEMA` 取**——后者只有 5 个 kind。
        committed = replace(self._committed,
                            committed_rows={name: 0 for name in sorted(_ROW_KIND_NAMES)},
                            source_commit_seq=0)
        self._write_commit(committed)
        self._committed = committed
        self._sync_providers()

    # ---- 目录锁（spec-1 §10.2） ----

    def _acquire_lock(self) -> None:
        """取目录锁；把**内部类型** `DataDirBusy` 转抛成公开的 `Busy`。

        为什么要转抛：`Busy` 是 `DataDirBusy` 的**子类**，父类不会被子类接住——`pytest.raises(Busy)` 与「子进程里 `except Busy: sys.exit(2)`」都抓不到直接冒出来的 `DataDirBusy`（那会退 1）。**不许**反过来让 `lockfile` 抛 `Busy`（会造 import 环），也**不许**吞掉它（「有写者」就变成静默降级）。
        """
        try:
            self._lock.acquire()
        except DataDirBusy as exc:
            raise Busy(str(exc)) from exc

    def _release_txn_lock(self) -> None:
        """还掉 `_begin` 那一次进入（**只还一次**；没有窗口时是空操作）。

        `_commit_atomically` 与 `_rollback` 各调一次：只还一处会留下永久 +1，下一次 `_begin` 变 2、永远回不到基线，而只测回滚的用例一条都不会红。
        """
        if not self._txn_lock:
            return
        self._txn_lock = False
        self._lock.release()

    @property
    def lock_depth(self) -> int:
        """**嵌套节段**的层数（spec-1 §10.2 的接线判据）。

        口径：**开库那次长持不计**，所以「没有事务在飞」时是 0；`_begin` 进入 +1、提交/回滚还掉。它数的是 `DataDirLock` 的进入层数减一，**不是第二把锁**：同一实例的重入只加计数、不碰内核。开库的长持由 `self._lock.held` 表示。
        """
        return max(0, self._lock.depth - 1)

    def _load(self, meta: Path) -> None:
        payload = json.loads(meta.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or "columns" not in payload:
            raise ValueError(
                f"schema.json 的形状不认识（没有 columns 这一段）：{meta}——"
                f"它应该是一个多模型库的元信息，不是别的 JSON")
        self._columns = {k: tuple(v) for k, v in payload["columns"].items()}
        self._indexed = {k: tuple(v) for k, v in payload.get("indexed", {}).items()}
        #: 「这个库是谁建的」——**就在这份已经解析过的 payload 上顺手取**，不再 `read_text` 一遍（同一份文件两处解析，
        #: 改动时必然只改一处）。**老库没有 `embedding` 这一段是常态**：读作「没记录」，不读作「建库时不需要模型」。
        section = payload.get("embedding")
        #: `embedding_recorded` 就是这一段的 `name` ⇒ 六个键在内存里也**只有这一份**，`embedding_identity` property 把它
        #: 按六格展开成只读副本。
        self._embedding_section: dict = section if isinstance(section, dict) else {}
        self.embedding_recorded: str | None = self._embedding_section.get("name")
        #: 「每个 kind 的哪一列是向量文本来源」。**老库没有这一段** ⇒ 空字典 = **一条口径都不知道**：校验器因此不敢放行
        #: 任何缺向量的实体（退回「可向量化就要有向量行」），装载器要跳过没有文本的实体时**当场报错**。把它读成
        #: 「每个 kind 都没有文本列」会让缺向量**永远**被放行——那是静默的错答案。
        text_section = payload.get("vector_text")
        self.vector_text: dict[str, str] = (
            {str(kind): str(column) for kind, column in text_section.items()}
            if isinstance(text_section, dict) else {})

        #: 行段载荷的编码（schema.json 里没有这个键 = 老库 = json）。
        #: 认不出的值**当场拒绝**：静默按 json 读一个压缩段，会把块头当成"行长"解出垃圾行。
        encoding = payload.get("row_encoding", ROW_ENCODING_JSON)
        if encoding not in ROW_ENCODINGS:
            raise UnsupportedFormat(
                f"schema.json 里的 row_encoding={encoding!r} 不认识（可用："
                f"{' / '.join(ROW_ENCODINGS)}）——这一版读不了那种行段编码（{meta}）")
        self.row_encoding = str(encoding)

    @property
    def embedding_identity(self) -> dict:
        """`schema.json` 的 `embedding` **六键**（只读副本；`None` = 那一格未记录）。

        为什么是 property 而不是再存一份字段：六格的真值只有盘上那一份，在这里再维护一份可变字典就等于允许「内存说 A、盘上说 B」，而那种不一致**什么都不会报错**。

        老库（没有 `embedding` 段，或者只有 `{'name': ...}`）⇒ 缺的格一律 `None`：`None` 是「这一项没有值」，不是「没有这一项」——六键**恒在**。`query_side` 是**建库那一刻声明的**那一个：引擎事后改了用哪一侧，这个记录不会跟着变（那正是「声明」与「实测」要分开的理由）。
        """
        section = self._embedding_section
        return {key: section.get(key) for key in EMBEDDING_IDENTITY_KEYS}

    @property
    def commit_point(self) -> dict:
        """提交点读数（六格）——`state_digest` 那一层**不再解析一遍 `commit.json`**。

        六格与 `_Committed.to_payload()` 里那几行**同源**（同一份 `self._committed`），`lengths` / `committed_rows` 是副本（改它不会改到提交点）。`format_version` 取的是本模块认的 `COMMIT_FORMAT`：`from_payload()` 只放行这一个版本，能打开就说明盘上那个数就是它。
        """
        return {"format_version": COMMIT_FORMAT,
                "head": self._committed.head,
                "next_seq": self._committed.next_seq,
                "vector_dim": self._committed.vector_dim,
                "committed_rows": dict(self._committed.committed_rows),
                "lengths": dict(self._committed.lengths)}

    def rows_in(self, kind) -> int:
        """这个 kind 的行段总行数（**含已墓碑的行**——墓碑不改变行号空间）。"""
        name = _coerce_kind(kind).value
        self._columns_of(name)                 # 没有行形态的 kind 不该被顺手建出一个空段
        return len(self._rows_of(name))

    def live_rows(self, kind) -> int:
        """这个 kind 的**活行数**（已提交且未被墓碑遮住），**只读、不建段**。

        与 `all_rows(kind)` 的区别是**不物化整表**：只读行段的偏移表（按提交长度切已提交的行数）与已提交的墓碑行号集合再相减，一条 payload 都不解析。

        **段文件不存在 ⇒ 0**：走 `_rows_of()` 会顺手建一个 0 字节的 `<kind>.rows`，那让「只读命令」有了副作用（空库上第一次 `mm-info` 会多出 5 个空段文件）。

        **段句柄复用**（措辞见 `_row_segment_for_visibility`）：打开的那个留在 `self._vis_rows` 里（而不是每次关掉重开，
        于是逐 kind 问 6 次只扫一遍段；写路径随后 `_rows_of()` 会把它**接管**过去，两本偏移表不会分家）。
        返回值的口径不变（提交行数 − 已提交墓碑数），`opened` 那一支现在恒为假。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)                 # 没有行形态的 kind 不该被当成 0 行
        segment, opened = self._row_segment_for_visibility(name)
        if segment is None:
            return 0
        try:
            committed = self._committed_rows_of(name, segment)
            dead = len(self._committed_dead_rows_of(name))
            return committed - dead
        finally:
            if opened:
                segment.close()

    def kinds(self) -> tuple[str, ...]:
        """这个库**有行形态**的 kind（**声明序**）。没建的空目录不是「空库」，是「还没有库」——返回空元组会让调用方看到「这个库一张表都没有」。"""
        self._require_schema()
        return tuple(self._columns)

    def _require_schema(self) -> None:
        """库必须已经建过。**没建的空目录不是"空库"**：任何需要 schema 的动作当场报错。"""
        if not self._columns:
            raise FileNotFoundError(
                f"不是多模型库（缺 schema.json）：{self.path}——建库要显式调 create()")

    def _columns_of(self, kind: str) -> tuple[str, ...]:
        """这张表的列。**库没建 / 没有这种实体 / 它没有行形态**三种都当场报错。"""
        self._require_schema()
        try:
            return self._columns[kind]
        except KeyError:
            raise ValueError(
                f"{kind} 没有关系投影（`DEFAULT_SCHEMA` 里没有它）；有行形态的是："
                f"{', '.join(self._columns)}") from None

    def _declared_indexes(self, kind: str) -> tuple[str, ...]:
        return self._indexed.get(kind, ())

    def indexed_columns(self, kind) -> tuple[str, ...]:
        """这个 kind 上**声明过索引**的列（不含主键——主键无条件维护）。

        **声明**而不是「索引文件在不在」：索引是派生结构，删掉文件之后**答案不变**（退回全表扫），所以「这一列能不能走索引路径」问的是声明。执行器拿它校验规划器的结论。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)
        return self._declared_indexes(name)

    def columns_of(self, kind) -> tuple[str, ...]:
        """这个 kind 的行段里**有哪些列**（`schema.json` 里那一份，声明序）。

        连接执行器（`relational/join.py`）动手之前要判「连接键那一列在这张表上存在吗」「这一列归哪张表」，而它认的表名是**存储层的 kind**（`answer`、主键列叫 `src_id`），`relational.schema` 里那张表却叫 `answers`、主键叫 `answer_id`。若拿 `DEFAULT_SCHEMA` 当这份真值，用**自定义 schema** 建的库就会按错的列名去校验：轻则报一句指错方向的「没有这一列」，重则把连接键判给错的那张表。

        口径与 `indexed_columns` 一致：**声明**，不是「扫一遍行段看看有什么列」（行段允许部分行，扫出来的并集随数据变）。
        """
        name = _coerce_kind(kind).value
        return self._columns_of(name)

    def column_statistics(self):
        """这个库**关系侧**的那份统计（`optimizer.stats.collect_relational`）。

        采集器在优化器那一层，而「这个库现在长什么样」只有库自己知道（`kinds()` / `rows_in()` / `all_rows()` / `columns_of()`）；这一层**只做转发，不做任何算术**。局部 import：`multimodel` 是存储层、`optimizer` 在它上面，模块级 import 会把依赖方向倒过来。

        **缓存**：`collect_relational` 会逐 kind 全表扫一遍（生产库 50,248 行 + 37 列 ⇒ 实测 1.036 s / 次），它被**每一次**查询触发，而 `selectivity_of` 在一次查询里还要被问几百次 ⇒ 那 1 秒是每次查询的固定开销。失效点就是 `_forget_read_caches()`（提交点换掉 / 回滚）。

        **口径**：统计是**估计**用的、不是事实来源，缓存的粒度是「**两次失效点之间**」——一批写事务**未提交期间**它是上一份。
        """
        if self._stats is None:
            from sentidb.optimizer import stats as optimizer_stats
            self._stats = optimizer_stats.collect_relational(self)
        return self._stats

    def column_statistics_deferred(self):
        """**先把列统计的子进程派出去**，返回一个"以后取结果"的句柄；不可并行 ⇒ `None`。

        存在的唯一理由（冷跑的墙钟怎么排的）：`mm-stats` 冷跑里 `column_statistics()` 之前
        还有约 1.8 s 的结构读数（`temporality_gaps` / `node_count` / `live_rows` /
        `version_index_size`），而子进程那笔 ~0.9 s 的启动税（重新 import numpy + 只读开库）
        完全可以叠在那段时间上。这一步**只把子进程派出去**：不读库、不算任何东西、
        不改 `self._stats`；结果由句柄的 `.result()` 取（它内部走的还是
        `optimizer.stats` 那一份 `collect_relational` 的拼装）。

        句柄有两个方法：`result()`（取统计，异常原样上抛）与 `abandon()`（不要结果了、
        直接关池，**幂等**——派工与收结果之间出异常时必须能把子进程收掉，否则一次失败的
        `mm-stats` 会留下一批占着文件句柄的僵尸进程）。

        拿不到句柄的三条路（都返回 `None`，调用方照旧走 `column_statistics()`）：已经有
        快照、开关说串行（`SENTIDB_NO_PARALLEL` / pytest / 非本包主模块）、或者
        `_parallel_reader_args()` 说这个 store 现在不能并行（有写事务在飞）。
        """
        if self._stats is not None:
            return None                     # 已经有快照：没有要算的东西
        from sentidb.optimizer import stats as optimizer_stats
        return optimizer_stats.start_collect_relational(self)

    def _rows_of(self, kind: str) -> RowSegment:
        if kind not in self._rows:
            p = self.path / f"{kind}{ROW_SUFFIX}"
            if self.recover == "report" and not p.exists():
                # report 模式**不建空段**：`RowSegment(create=True)` 会写出一个文件，而「读一个从来没有行段的 kind」
                # 不该改盘。这里返回只回答「0 行」的替身——写路径在 report 模式下已在入口被拒，走不到它。
                self._rows[kind] = _AbsentRowSegment(p)
                return self._rows[kind]
            # 读路径（`live_rows` / `read_committed`）已经把这个段扫过一遍了 ⇒ **接管同一个句柄**，不再扫第二遍
            # （大库 6 个 kind 的 `all_rows` 省掉一次 ~180 MB 的重复扫段）。接管之后它与 `_rows_of` 自己开出来的那个
            # 完全等价：都是 `create=False`（文件在）、都要把进程内墓碑放回内存台账（见下），行偏移表随后由本对象
            # 与写路径**共用**——两本各记一份偏移表才是真正危险的那个方向。
            borrowed = self._vis_rows.pop(kind, None) if p.is_file() else None
            if borrowed is not None:
                self._rows[kind] = borrowed
            else:
                self._rows[kind] = RowSegment(
                    p, create=not p.exists(),
                    blocked=self.row_encoding == ROW_ENCODING_BLOCKS)
            # 上一次事务回滚/丢弃孤儿尾巴时把段对象丢了，**进程内墓碑要放回去**：不放的话，「同一个身份写第二遍」下掉的
            # 旧行会在同一进程里复活，而 `verify()` 会把这件自己造出来的事报成「派生结构与事实来源对不上」。
            # **只恢复内存台账、不写盘**（盘是权威）：这些墓碑本来就在**已提交的** `.del` 里；再走 `tombstone()` 的写路径
            # 没有意义，而它默认的 `death_seq=0` 一旦真写下去就是「静默改坐标」。台账形状是 `{行号: death_seq}`：给
            # `()` / `[]` 会让 `_restore_tombstones` 当场报「形状不对」（**缺 seq 不许默认 0**）。
            self._rows[kind]._restore_tombstones(self._row_tombstones.pop(kind, {}))
        return self._rows[kind]

    # ------------------------------------------------------------ 索引文件的进出

    def _index_path(self, kind: str, column: str) -> Path:
        return self.path / f"idx-{kind}-{column}.btree"

    def _index_if_present(self, kind: str, column: str) -> BTreeFile | None:
        """**读路径**：有就打开，没有就返回 `None`（读路径绝不「顺手建一棵空树」）。

        建一棵空树的后果不是报错，是「查出来少行」——空索引看起来就像「这一列没有值」。
        """
        key = (kind, column)
        idx = self._index.get(key)
        if idx is not None:
            return idx
        p = self._index_path(kind, column)
        if not _index_file_ready(p):
            return None
        idx = BTreeFile(p, order=self.order, create=False)
        self._index[key] = idx
        return idx

    def _index_for_write(self, kind: str, column: str) -> BTreeFile:
        """**写路径**：现建索引树之前，先把**已有的行**补进去（自愈）。

        没有这一步：索引文件被删掉（或者上一次写到一半失败）之后，`put_row` 会现建一棵空树、只放新条目——于是这棵索引**只有新行，查出来少行而且不报错**。
        """
        key = (kind, column)
        idx = self._index.get(key)
        if idx is not None:
            return idx
        p = self._index_path(kind, column)
        if _index_file_ready(p):
            idx = BTreeFile(p, order=self.order, create=False)
        else:
            idx = BTreeFile(p, order=self.order, create=True)
            try:
                self._fill_index(kind, column, idx)
            except BaseException:
                # 补不完就**不留半棵索引**（与"失败追加不留半截行"同一条裁定）
                idx.close()
                p.unlink(missing_ok=True)
                raise
        self._index[key] = idx
        return idx

    def _fill_index(self, kind: str, column: str, idx: BTreeFile) -> int:
        """把行段里**已有的行**补进 `idx`（索引是派生的，随时可从行段重建）。

        **按 key 升序装载**，不是按 `row_id`：这是 `≤60 B/条` 的第二把杠杆——顺序插入时每次分裂都发生在最右端，分裂策略因此可以**右倾**，实测填充率 **0.95**；按 `row_id` 装的插入序对 key 来说是随机的，均衡填充率只有 ~0.693，那时 `idx-user-src_id` 是 **64.5 B/条**。两条路径的数都要报，**不许只报好的那条**。

        **确定性**：`pairs.sort()` 对 `(索引键, row_id)` 做全序排序，不碰 `dict`/`set` 的迭代序 ⇒ 同一份行段两次重建逐字节相同，跨 `PYTHONHASHSEED` 也相同；同一个键挂多个值时，值仍按 `row_id` 升序追加。
        """
        count = 0
        seg = self._rows_of(kind)
        pairs: list[tuple[tuple, int]] = []
        for row_id in range(len(seg)):
            row = self._row_at(kind, row_id)
            if not row:                      # 墓碑行（或者根本没有这一行）
                continue
            value = row.get(column)
            if value is None:
                continue
            key = EntityKey(kind, row[PK_COLUMN])
            pairs.append((self._checked(_idx_key(value, key),
                                        where=f"行 {row_id} 的 {kind}.{column}"),
                          row_id))
        pairs.sort()                         # (键, row_id)：键升序，同键按 row_id 升序
        for index_key, row_id in pairs:
            idx.put(index_key, row_id)
            count += 1
        return count

    def _checked(self, index_key: tuple, *, where: str) -> tuple:
        """键长校验：**先于任何写入**。撑爆结点页是写盘时才发现的，那时一半的写已经发生。"""
        length = len(json.dumps(list(index_key), ensure_ascii=False,
                                separators=(",", ":")).encode("utf-8"))
        if length > self.key_limit:
            raise ValueError(
                f"{where} 的索引键有 {length} 字节，超过业务上限 "
                f"`MAX_INDEX_KEY` = {self.key_limit} 字节。"
                f"这个上限**不是**页容量派生（T-l2 之后一页按字节装满，与 order 解耦，"
                f"见 D-41）：它是「这一列该不该建索引」的契约。"
                f"这一列太长了，不该建索引——长文本请先做前缀/哈希列")
        return index_key

    def _index_entries(self, key: EntityKey, row: dict) -> list[tuple[str, tuple]]:
        """这一行要写进哪些索引（**主键 + 声明过的列**），并在这里把键长全验一遍。"""
        out: list[tuple[str, tuple]] = []
        for column in (PK_COLUMN,) + self._declared_indexes(key.kind):
            value = row.get(column)
            if value is None:                # `is not None` 先于"真假"：0 与 "" 都要进索引
                continue
            index_key = _idx_key(value, key, where=f"{key.kind}.{column}")
            out.append((column, self._checked(index_key, where=f"{key.kind}.{column}")))
        return out

    # ------------------------------------------------------------ 写

    def put_row(self, key: EntityKey, values: dict) -> int:
        """插一行，**并更新它身上每一个索引**。返回新行的行号。

        漏更新某一个索引的后果不是报错，是「刚插的数据按那一列查不到」——看起来像那条数据没有那个属性。

        **同一个身份写第二遍是「换掉」**（下掉旧行的索引项并记墓碑），不是「再插一条」：再插的话按主键查会拿到**旧的那条**，新数据看起来没生效——一个静默的错答案。

        **这一条也是一次提交**：行段是投影，索引是派生结构。提交点是行段那一段字节，索引在**提交之后**才动——索引只能指向提交过的行。**批里走 `RowOp`**：同一个口径、同一个写函数，差别只在「提交点换几次」。
        """
        values = self._check_row_values(key, values)
        self._begin()
        try:
            row_id, old_rows, handles = self._write_row_only(key, values, None)
            self._before_commit(False)
            self._commit_atomically()
        except BaseException:
            self._rollback()
            raise
        self._apply_row_work(key, row_id, old_rows, handles)
        return row_id

    def _check_row_values(self, key, values) -> dict:
        """`put_row` 的形状校验（**一个字节都不写**）。"""
        if key is None:
            raise ValueError("put_row 的 key 不能是 None（没有身份的行走不进这张表）")
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"put_row 的 key 必须是 EntityKey（身份由 `identity` 归一），"
                f"收到 {type(key).__name__}：{key!r}")
        if values is None:
            raise ValueError("put_row 的 values 不能是 None（要写空行请写 {}）")
        if not isinstance(values, dict):
            raise ValueError(
                f"put_row 的 values 必须是 dict，收到 {type(values).__name__}：{values!r}")
        return values

    def _write_row_only(self, key, values, _fail_after) -> tuple[int, list, list]:
        """`put_row` 的**写那一半**（只追加行投影、**墓碑也在这里写下**，**不提交**）。返回的东西与 `_write_entity` 同形。

        **墓碑的写点与 `_write_entity` 完全同形**（spec-1 §3.2 ③）：漏了它，`put_row` 从此不打墓碑，「同一身份写第二遍是换掉」直接死——那一行**留在盘上活着**，而进程内读侧因为索引下掉了旧项而看起来「换掉了」。
        """
        self._check_row_values(key, values)
        columns = self._columns_of(key.kind)
        row = self._row_payload(key, values, columns)
        # 索引键/控制字符校验**先于追加**：`_rollback` 只截 `self._pending` 里记过的文件，而 `_note(行段)` 在追加之后 ⇒ 追加之后才炸会留下一条**没记账的孤儿行**。
        version_key = _version_index_key(key.kind, key.src_id)
        entries = self._index_entries(key, row)       # 校验全部先于写盘
        old_ids = self._row_ids_of(key)               # 旧的同一个身份（0 或 1 条）
        handles = [(column, self._index_for_write(key.kind, column), index_key)
                   for column, index_key in entries]
        row_id = self._rows_of(key.kind).append(
            json.dumps(row, ensure_ascii=False).encode("utf-8"))
        # **与 `_write_entity` 同形**：版本行登记在 `_note(行段)` 之前（落盘在 `_before_commit()`）。漏了它就等于「没有文本的实体」
        # 永远没有版本行——而那正是对拍要报的那一类缺口。
        self._register_version(key, row_id, version_key)
        self._note(f"{key.kind}.rows")
        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]
        for old, _payload in old_rows:
            self._rows_of(key.kind).tombstone(old, self._pending_seq)
            self._note(self._rows_of(key.kind).del_name)
        self._pending_row_ids.setdefault(key, []).append(row_id)
        self._fail_now("row", _fail_after)
        return row_id, old_rows, handles

    def _row_payload(self, key: EntityKey, values: dict, columns: tuple[str, ...]) -> dict:
        """要落进行段的载荷：调用方的值 **+ 身份**（身份是行段自己的一部分）。"""
        unknown = [name for name in values if name not in columns]
        if unknown:
            raise ValueError(
                f"{key.kind} 没有这些列：{', '.join(sorted(unknown))}——"
                f"它的列是：{', '.join(columns)}。静默收下的后果是这条数据按那一列查不到，"
                f"看起来像它没有那个属性")
        row = dict(values)
        if PK_COLUMN in row:
            given = EntityKey(key.kind, row[PK_COLUMN])
            if given.src_id != key.src_id:
                raise ValueError(
                    f"values 里的 {PK_COLUMN}={row[PK_COLUMN]!r} 与 key 的 {key.src_id!r} "
                    f"不是同一个身份——一条行段记录只能有**一个**身份")
        row[PK_COLUMN] = key.src_id
        return row

    def _row_ids_of(self, key: EntityKey, *, include_pending: bool = True) -> list[int]:
        """这个身份现在落在哪些行号上。有主键索引就查它，没有就**全表扫**。

        **走索引那一支要把本批刚追加的行补上**（spec §4.6.2 的第三个投影）：主键索引是**提交之后**才写的（崩在提交之前不许留下指向不存在行的条目），所以一个「天真批提交」里，同一身份写第二次时索引里还看不到第一次那一行 ⇒ 不记死它 ⇒ 提交后**行段里两行活行**。全表扫那一支不用补：段对象的行偏移表在 `append` 那一刻就更新了，补了反而重复。

        ## `include_pending` 是**显式形参**、默认 `True`

        **写路径必须传默认值（含本批）**：`_write_entity` / `_write_row_only` / `delete_many` 的旧行来源要靠它看见同一批里刚追加的行。**`get_row` 是默认读**，传 `False`——它只看提交点。

        ⚠️ **默认值不许省**：`_write_row_only` 里 `old_ids = self._row_ids_of(key)` 那一行是 `scripts/mutation_line5_task5_multimodel.py` 的 MUTM06 锚点原文，把签名改成无默认值会让锚点匹配 0 次。

        ⚠️ **无索引那一支的边界**：`include_pending=False` 时全表扫只走 `range(_committed_rows_of(...))`（按提交点里的字节长度截，O(1)/行），而且**被本批未提交墓碑遮住**的行要用 `read_raw` 再判一次身份（那一行在提交点里还活着，不许因为一笔未提交的删除而消失）。这条分支**公开路径不可达**：`_index_for_write()` 在 append 之前就把主键索引建好；只有删掉 `idx-*.btree` 才会落到这里——只清 `self._index` **不成立**（`_index_if_present()` 会从盘上重开那棵旧索引，而写句柄未刷盘 ⇒ 它可能读到 0 条）。
        """
        idx = self._index_if_present(key.kind, PK_COLUMN)
        if idx is None:
            out = []
            seg = self._rows_of(key.kind)
            limit = len(seg) if include_pending else self._committed_rows_of(key.kind, seg)
            for row_id in range(limit):
                row = self._row_at(key.kind, row_id)
                if not row and not include_pending:
                    # 本批的墓碑写在提交之前（spec-1 §3.2 ③）⇒ `_row_at()` 会把它遮住。**默认读只看提交点**：按原始
                    # 字节再判一次身份，未提交的墓碑不许让已提交的行消失。
                    row = _row_payload_from_blob(
                        seg.read_raw(row_id),
                        path_name=f"{key.kind}{ROW_SUFFIX}", row_id=row_id)
                if row and row.get(PK_COLUMN) == key.src_id:
                    out.append(row_id)
            return out
        if not include_pending:
            return idx.get(_idx_key(key.src_id, key))
        return idx.get(_idx_key(key.src_id, key)) + list(self._pending_row_ids.get(key, ()))

    def _unindex_row(self, key: EntityKey, row_id: int, payload: dict | None = None) -> None:
        """把 `row_id` 这一行从它身上的**每一个**索引里下掉（更新/删除时用）。

        `payload` **必须由调用方在写墓碑之前读下来**：墓碑一写，`_row_at()` 就返回 `{}`，这里会静默地什么都不下掉 ⇒ 索引每换一行就长一条，而查询结果照样对（只是索引越用越大）。`None` 只服务「这一行还活着」的调用方。
        """
        row = self._row_at(key.kind, row_id) if payload is None else payload
        if not row:
            return
        for column in (PK_COLUMN,) + self._declared_indexes(key.kind):
            value = row.get(column)
            if value is None:
                continue
            idx = self._index_if_present(key.kind, column)
            if idx is None:
                continue
            idx.delete(_idx_key(value, key), row_id)

    def drop_indexes_for_test(self) -> None:
        """**只为判据存在**：关掉并删掉所有索引文件（行段一个字节都不动）。名字里带 `for_test` 是刻意的——它是测试钩子，不是 API。删完之后读仍然正确（退回全表扫），下一次写会把索引**重建出来**。"""
        self._refuse_write("删索引文件（`drop_indexes_for_test`）")
        for idx in self._index.values():
            idx.close()
        self._index.clear()
        for p in sorted(self.path.glob("idx-*.btree")):
            p.unlink()

    def index_entries(self, kind, column: str) -> int:
        """这一列索引里的**条目数**（读数，不是事实来源）。没有这棵索引 ⇒ 0。

        它是「更新时**有没有把旧项的索引项下掉**」唯一的可观测形式：指向墓碑行的旧条目读路径只能跳过它，谁也不会再回收——于是「没下掉」既不改结果、也不改取数次数，只让索引**每换一行就长一条**。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)
        idx = self._index_if_present(name, column)
        return idx.stats()["entries"] if idx is not None else 0

    def rebuild_indexes(self) -> int:
        """从行段把**全部声明过的索引**重建出来，返回写进去的条目数。索引是可从事实来源重建的派生结构（spec §6 的 I-MODEL）——这条是它的可观测形式。"""
        self._refuse_write("重建索引（`rebuild_indexes`）")
        for idx in self._index.values():
            idx.close()
        self._index.clear()
        for p in sorted(self.path.glob("idx-*.btree")):
            p.unlink()
        entries = 0
        for kind in self._columns:
            for column in (PK_COLUMN,) + self._declared_indexes(kind):
                idx = self._index_for_write(kind, column)
                entries += idx.stats()["entries"]
        return entries

    # ------------------------------------------------------------ 读

    def get_row(self, key: EntityKey) -> dict | None:
        """按主键取一行（**走主键索引**）；没有这一行、或那一行**已提交**的墓碑 ⇒ `None`。

        **默认读只看提交点**：`_row_ids_of(key, include_pending=False)` 看不见本批刚追加的行；**墓碑也按提交点判**——`_row_at()` 会把**本批未提交**的墓碑也遮住，所以只认 `_committed_dead_rows_of()` 里那些（记录落在 `lengths['<kind>.rows.del']` 之内）。同一 key 在事务里被覆盖时 `get_row` 因此返回**旧值**，与 `read_committed().keys()` 仍含该 key 同一条口径——未提交的删除不许让已提交的数据消失。无索引那一支的边界见 `_row_ids_of`（公开路径不可达）。

        ⚠️ **读不到已提交的墓碑字节 ⇒ 拒绝回答**（与 `read_committed()` 同一条）：`.del` 在 `lengths` 里有长度、而它**比提交长度短或整份没了** ⇒ `Corrupt`。不许靠索引/内存里的旧墓碑集编一个 `None` 或旧值——「读不到就不能编」。**活行只付 O(1) 的形状检查**（存在性 + 大小 + 4 B 头）；整份读 `.del`（O(已提交墓碑数)）只发生在**墓碑路径**。

        ⚠️ `_row_at` 的**全局**语义不许改：内部写路径（`delete_many` 的幂等判定、`_live_rows`）需要看见本批的墓碑；截断只发生在**这个默认读口**。
        """
        key = _require_entity_key(key, where="get_row")
        self._columns_of(key.kind)
        # **先过形状门**：这一步在「索引里没有这一行」时也必须发生，否则一份坏掉的 `.del` 会被索引/内存的旧集合悄悄补成
        # 「已提交删除 ⇒ None」。O(1)，不解析记录。
        self._check_committed_tombstones_readable(key.kind)
        # **行段形状门**：提交点说这个 kind 有 N 行、盘上不够（或整份没了）⇒ `Corrupt`。不判的话 `_row_at()` 会在截短的段上抛
        # `IndexError`（把「库坏了」说成「行号越界」）。段已在 `self._rows` 里时门是**零 I/O**；否则只做一次 `stat` 的字节门。
        self._check_row_segment_shape(
            key.kind, self._rows.get(key.kind), where="get_row()")
        committed_dead: frozenset[int] | None = None
        for row_id in reversed(self._row_ids_of(key, include_pending=False)):
            row = self._row_at(key.kind, row_id)
            if row:
                return row
            if committed_dead is None:
                committed_dead = self._committed_dead_rows_of(key.kind)
            if row_id in committed_dead:
                continue            # 提交过的墓碑：这一行在默认读里确实不在了
            # 走到这里 ⇒ 遮住它的是**本批未提交**的墓碑：默认读要返回提交点那一版。
            blob = self.read_raw(key.kind, row_id)
            if not blob:
                continue
            row = _row_payload_from_blob(
                blob, path_name=f"{key.kind}{ROW_SUFFIX}", row_id=row_id)
            if row:
                return row
        return None

    def all_rows(self, kind) -> list:
        """**全表扫**：按行号顺序逐行读，返回 `[(EntityKey, 行), …]`（跳过墓碑行）。

        **这就是「没有可用索引」时执行器发出的取数动作**。它与 `scan_index` 的兜底读的是同一批行，差别只在「要不要按列值筛」——**返回必须逐条相同**。一次 `_row_at` 算一次取数动作（`row_reads`），所以「全表扫 vs 索引扫」是可读的。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)
        seg = self._rows_of(name)
        seg.preload()
        out = []
        for row_id in range(len(seg)):
            row = self._row_at(name, row_id)
            if not row:                      # 墓碑行（或者根本没有这一行）
                continue
            out.append((EntityKey(name, row[PK_COLUMN]), row))
        return out

    def fold(self, kind, *, init, step):
        """**流式折叠**：逐行喂 `step`，**不物化整表**。

        `all_rows()` 把整表变成 `[(身份, 行), …]`：`answer` 是 9.8 KB/行，10 万条一次物化 ≈ 980 MB；而分组聚合要的只是「一行一行喂进累加器」，中间那份列表从头到尾没人读。

        ```python
        acc = store.fold(kind, init=init, step=step)
        # 每次调用：acc = step(acc, EntityKey(kind, src_id), row)
        ```

        * **顺序**：行号序，与 `all_rows(kind)` **逐条相同**；
        * **墓碑**：跳过的规则与 `all_rows` **同一个**（`_row_at` 对墓碑行返回 `{}`）；
        * **一行只用一次**：`row` 是**这一行**的字典，`step` 不许把它存下来——存下来就等于自己把整表物化了；
        * **`init` 原样返回**（空表 ⇒ 返回 `init`，`row_reads` 一个都不花）；
        * **只读**：不建段、不写盘（`recover='report'` 的快照上照样能跑）。

        `_rows_of()` + `_row_at()` + 「墓碑行返回 `{}`」这条判定**都是同一份**。`all_rows` 那段四行循环体**没有搬进这里**：它是 `scripts/mutation_line5_task10_executor.py` 的 `A_ALLROWS_TAIL` 锚点原文，搬走会让 `--check` 当场 BAD；两条路逐行相等由判据钉着。

        ## 代价（如实登记）

        一趟 = 该 kind 的活行数。**不做索引下推**：`scan_index` 返回的是物化列表，复用它等于把「流式」丢掉。
        """
        if step is None or not callable(step):
            raise ValueError(
                f"fold 的 step 必须可调用（`step(acc, key, row) -> acc`），收到 "
                f"{type(step).__name__}：{step!r}——没有它就没有折叠这件事")
        name = _coerce_kind(kind).value
        self._columns_of(name)                 # 没有行形态的 kind 当场报错（不建空段）
        segment = self._rows_of(name)
        # **不调 `preload()`**：它把整段载荷读进 `_payloads`，于是"流式"变成"物化整表"，
        # 峰值内存随行数线性涨（判据 `test_engine_fold.py::test_fold_peak_memory_…`）。
        # 逐行走 `read_raw()` 的 seek+read，一行进、一行出，内存与行数无关。
        accumulator = init
        for row_id in range(len(segment)):
            row = self._row_at(name, row_id)
            if not row:                        # 墓碑行（与 `all_rows` 同一条判定）
                continue
            accumulator = step(accumulator, EntityKey(name, row[PK_COLUMN]), row)
        return accumulator

    def iter_row_payloads(self, kind):
        """**不解 JSON 的行流**：按行号序产出 `(row_id, payload_bytes)`，跳过墓碑行。

        ## 它为什么存在（只用在一处）

        `all_rows()` / `fold()` 交付的是**解好的 dict**。可是有一类调用只要回答
        「**某一列的字节**在不在这一行里」：`mm-graph --seed <url_token>` 要在
        126,308 行 / 43 MB 的 `user` 表里找**一个**人，为它把整表 `json.loads` 一遍
        实测 **1.2–1.5 s**（cProfile 里 cumtime 2.945 s），而把同一批字节流出来做
        `needle in payload` 实测约 **0.1–0.25 s**（其中纯 `in` 判定 40–60 ms，其余是
        整段读入与逐行切片）。这个口把「行的原始字节」交出去，让调用方**先筛后解**：
        只有命中预筛的那几行才值得 `json.loads`。

        ## 契约

        * **顺序**：行号序，与 `all_rows(kind)` / `fold(kind)` 逐行相同；
        * **墓碑**：跳过规则与它们**同一条**（`segment._tombstones`，正是
          `RowSegment.read()` 判墓碑用的那一格），旧行不会混进来；
        * **载荷是原始字节**：不含 4 B 长度前缀。**不保证是合法 JSON**——本口不解析、
          也不替调用方校验；要 dict 请走 `all_rows()` / `fold()`；
        * **只读**：不建段（缺段的 kind 产出空流，**不写 0 字节的 `<kind>.rows`**）、
          不写盘，`recover="report"` 的只读快照上照样能跑；
        * **不记 `row_reads`**：这不是「取一行」的读动作，而是整段一次读入、按偏移切片
          （`RowSegment.iter_payloads()`）。把它计成 N 次取数会让 `row_reads` 这把尺子
          把「先筛后解」读成「全表逐行读」。

        ## 它**不替代** `all_rows()` / `fold()`

        那两条是「行 → dict」的交付口，语义包含载荷校验（`_row_payload_from_blob` 的
        报错）、身份构造与墓碑判定。本口只管字节：解析与校验留在调用方手上，**不要把
        它当成第二条 `all_rows`**。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)                 # 没有行形态的 kind 当场报错（也不建空段）
        # **不建段**：先看段文件在不在（`defects._scan_rows` 同一条判据）。在 ⇒ 取
        # `all_rows()` / `fold()` 用的**同一个**段对象；不在 ⇒ 空流，**一个字节都不建**
        # ——`_rows_of()` 对缺段会 `create=not p.exists()`，只读一次就在盘上留下一个
        # 空段，那是只读命令不该有的副作用。
        if not (self.path / f"{name}{ROW_SUFFIX}").is_file():
            return
        segment = self._rows_of(name)
        # 与 `all_rows` / `fold` 同一条墓碑判定：`RowSegment.read()` 判的正是这一格。
        # `_AbsentRowSegment`（report 模式的空替身）没有这一格，但它也没有载荷。
        dead = getattr(segment, "_tombstones", ())
        for row_id, blob in segment.iter_payloads():
            if row_id in dead:                 # 墓碑行：字节还在，内容不算数
                continue
            yield row_id, blob

    def scan_index(self, kind, column: str, low, high=None, *,
                   limit: int | None = None) -> list:
        """在 `column` 上按 `[low, high)` 扫，返回 `[(EntityKey, 行), …]`；`high=None` 表示**无上界**。

        **有索引就走索引，没有就全表扫**——两条路的返回必须**逐条相同**（含顺序），差别只在 `row_reads` 上。`high=None` 是**显式的无上界**，不是「没给参数」：`voteup_count > 100` 这类开区间是常态，拿魔数当上界会**静默少返回行**；要空区间请传 `high=low`。

        ⚠️ **端点与列不在同一个类型族 ⇒ 当场报错，不许静默空集**：`scan_index('answer', 'voteup_count', '100')` 会返回 **0 行且不报错**（而整数 `100` 是 39 行）。CLI 的旗标值**一律是字符串**，任何「把参数直接交给 scan_index」的实现都会静默给出空集，而空集看起来像「这一列没有这些值」。检查只在**结果为空**、且端点**可能本该是数字**时做：非空结果已经证明端点落在值域里，而文本端点的空结果就是「没有这些文本」——两种情形都不必再解析行（多读一行会改写调用方的工作读数）。

        ## `low=None`：**显式的无下界**（本轮为主键快路加的；默认行为不受影响）

        `low` 的老契约不变（必须给得出 `_sort_key` 的值）。新加的 `None` 只表示「从头扫」：主键快路要的是「这个 kind 按索引序的前 N 行」，它没有端点，而拿魔数当端点会重演上面那句 `high=None` 的理由——猜一个「够小」的值，猜小了就**静默少扫**。

        ## `limit`：数到 `limit` 条**活行**就停（默认 `None` = 现在的行为，一字不改）

        这是本参数存在的**全部**理由：没有它，为了打印 10 行也要把整表物化一遍
        （`mm-relational --kind user --limit 10` 实测 3.7 s，其中 `all_rows` 2.09 s +
        分页排序 0.425 s）。走索引时从 `low` 落点那片叶子顺着叶子链读，攒够 `limit` 条
        活行立刻返回——**不再往后扫叶子页，也不再为后面的行 `_row_at`**。树序升序 ⇒
        提前停只会丢尾巴，返回的恰好是无限版结果的前 `limit` 条。

        没有索引那一支**省不掉取数**：`_scan_all` 要先扫完整表才能按索引序重排，它只把
        重排后的结果截到 `limit`（结果逐条相同，省的是调用方拿到的行数）。这正是
        「索引到底在不在」的差别，不藏。

        ⚠️ 空结果的**类型族检查**在 `limit` 给出来时**不做**：`limit=0` 的「空」是调用方
        要的 0 条，不是「类型对不上」——把这两种空混成一句报错，就是在给一个没问的问题
        报错。默认 `limit=None` 时那一句一字不改。
        """
        name = _coerce_kind(kind).value
        columns = self._columns_of(name)
        if column not in columns:
            raise ValueError(
                f"{name} 没有 {column!r} 这一列；它的列是：{', '.join(columns)}")
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int):
                raise ValueError(
                    f"limit 必须是整数或 None，收到 {type(limit).__name__}：{limit!r}")
            if limit < 0:
                raise ValueError(
                    f"limit 不能是负数：收到 {limit}（0 = 一条也不要）")
        where = f"{name}.{column} 的范围端点"
        low_key = None if low is None else _sort_key(low, where=f"{where}（下界）")
        if high is not None:
            high_key = _sort_key(high, where=f"{where}（上界）")
            if low_key is not None and \
                    _family_of(low, where=f"{where}（下界）") != \
                    _family_of(high, where=f"{where}（上界）"):
                raise ValueError(
                    f"{where}的类型不一样：下界 {type(low).__name__}、上界 "
                    f"{type(high).__name__}——一个 int 与一个 str 之间没有有意义的区间")
            if low_key is not None and low_key > high_key:
                # G105 推论 1 的现场：端点反了**不报错**，只静默少行（甚至一条都没有）
                raise ValueError(
                    f"{where}反了：下界 {low!r} 排在 {high!r} 后面——`[low, high)` 会是一个"
                    f"空区间，而空结果看起来像'这一列没有这些值'")
        else:
            high_key = None
        found = self._scan_range(name, column, low_key, high_key, limit)
        if not found and limit is None and _numeric_endpoint(low):
            # **空结果不是结论**：先问一句「端点与这一列存的值在同一个类型族里吗」。只在端点**可能本该是数字**时问：
            # 文本端点的空结果就是「没有这些文本」，再解析一遍行是白花的成本（多读一行会改写 `_graph_candidates` 的读数）。
            self._check_literal_family(name, column, low, high, where=where)
        return found

    def iter_index_keys(self, kind, column: str):
        """按**树序**逐个产出 `column` 这棵索引的键（只读、不取行、不动 `row_reads`）。

        ## 它为什么存在

        `cli._relational_default_order` 要在**这一次调用里**证明「主键索引序 == 默认排序序」
        才对这一个 kind 开快路。两条序不是同一个公式（`_sort_key`：text 原样 / int 加位数
        前缀；CLI 的 `_order_value`：纯数字串按数值、其余按字符串），所以「看起来差不多」
        不够——库里只要有一个 `"0"*32` 的 user id（`identity` 文档明说它是合法 CHAR(32)）
        或一个前导零的 bigint 串，两条序就会分岔，而分岔的表现是**顺序不对但不报错**。
        实测这 126,308 条键**第一次全读 0.35 s**（叶子页第一次解码；页缓存暖了之后约
        0.11 s），而同一批行 `_row_at` + `json.loads` 是 1.66 s（`mm-relational --kind user
        --limit 10` 的 profile 读数）：这次证明的价钱比逐行解析便宜约 5 倍。

        ## 契约

        * **顺序**：树序（`(kind, _sort_key(值), str(src_id))` 升序）；
        * **只读**：缺索引 ⇒ 产不出任何键（`_index_if_present`，**不建文件**）；
        * **不取行**：不调 `_row_at`，所以 `row_reads` 一个都不涨；
        * **墓碑旧项照原样产出**：这里读的是索引项本身，去重/跳过墓碑是取行那一侧的事
          （`scan_index`）。
        """
        name = _coerce_kind(kind).value
        columns = self._columns_of(name)
        if column not in columns:
            raise ValueError(
                f"{name} 没有 {column!r} 这一列；它的列是：{', '.join(columns)}")
        idx = self._index_if_present(name, column)
        if idx is None:
            return
        for page in idx._leaf_chain(idx._leftmost_leaf()):
            for index_key in page.keys:
                yield index_key

    def _scan_range(self, name: str, column: str, low_key: str | None,
                    high_key: str | None, limit: int | None = None) -> list:
        """`scan_index` 的**取数那一半**：有索引走索引、没有就全表扫。

        与「类型族检查」分开：那一句只在**结果为空**时做，两条取数路都要经过它，而这里只负责取数——分开之后索引路的 `_row_at` 次数不变（类型族检查不碰热路径）。

        `low_key=None` 是「无下界」（见 `scan_index`）。给了 `limit` 时**不再调
        `BTreeFile.range`**：它一次返回整段 `(键, 值)` 列表，调它就等于把「提前停」丢掉
        （正是 `--limit 10` 要避免的那 0.4 s）。这里走的是 `range()` 自己那三个读点
        （`_leaf_for` / `_leaf_chain` / 每页的 `keys` + `values`），比较条件与 `range()`
        逐字相同，只在攒够 `limit` 条活行时立刻返回。本轮不许改 `index/btree_file.py`，
        否则该在那一侧加一个 `range_iter()`；这条注释就是那个「为什么在这里」。
        """
        idx = self._index_if_present(name, column)
        if idx is None:
            return self._scan_all(name, column, low_key, high_key, limit)
        low = (name,) if low_key is None else (name, low_key)
        high = None if high_key is None else (name, high_key)
        out = []
        for page in idx._leaf_chain(idx._leaf_for(low)):
            for index_key, row_ids in zip(page.keys, page.values):
                if index_key < low:          # 起点那一片叶子上，low 之前的键不算
                    continue
                if high is not None and index_key >= high:
                    return out
                for row_id in row_ids:
                    row = self._row_at(name, row_id)
                    if not row:              # 指向墓碑行的索引项：它不该再出现
                        continue
                    out.append((EntityKey(name, index_key[2]), row))
                    if limit is not None and len(out) >= limit:
                        return out
        return out

    def _stored_family(self, name: str, column: str) -> str | None:
        """这一列**已存值**属于哪个索引族（`int` / `text` / 别的类型名）。

        **只服务** `_check_literal_family`，只在「索引扫结果为空」时被调用：那是唯一需要分清「真没有这些值」与「两端不在同一个类型族」的时刻。

        口径：**第一个有值的行**说了算（行号序，跳过墓碑行与 `None`）；同一列混两个族时按它判——那种列本来就没有可辩护的区间语义。一格值都没有 ⇒ `None`（空表/全空列上扫不到行是**真的没有**，不报错）。
        """
        segment = self._rows_of(name)
        for row_id in range(len(segment)):
            row = self._row_at(name, row_id)
            if not row:
                continue                     # 墓碑行
            value = row.get(column)
            if value is None:
                continue
            if isinstance(value, bool):
                return "bool"
            if isinstance(value, str):
                return "text"
            if isinstance(value, int):
                return "int"
            return type(value).__name__
        return None

    def _check_literal_family(self, name: str, column: str, low, high,
                              *, where: str) -> None:
        """端点 vs 列的类型族对不上 ⇒ **当场报错**（不许静默空集，见 `scan_index`）。

        只认 `int` / `text` 两族；列里存的是别的类型（浮点 / bool）时不判——那时「没有可辩护的区间语义」已经够糟，再加一句猜测性的报错只会掩盖真正的问题。调用点只有一个，而且只在**结果为空 + 端点可能本该是数字**时进来：这条守卫是为「CLI 把 `100` 传成 `'100'`」那种现场写的，不是给每次扫描加类型检查（那会多一次回表，把读数改掉）。
        """
        stored = self._stored_family(name, column)
        if stored not in ("int", "text"):
            return
        requested = {_family_of(value, where=where) for value in (low, high)
                     if value is not None}
        if requested == {stored}:
            return
        shown = f"{low!r}" + ("" if high is None else f" … {high!r}")
        raise ValueError(
            f"{where}：`{name}.{column}` 存的是 **{stored}** 一族的值，而这个范围给的是 "
            f"**{'、'.join(sorted(requested))}**（{shown}）——两端不在同一个类型族里，"
            f"索引键按族编码（int → 位数前缀 + 十进制数字，text → 原样），跨族的范围"
            f"**永远扫不到任何键**。所以这个空结果不是'这一列没有这些值'，是**类型对不上**："
            f"请按列的实际类型给端点（`column_statistics()` 的列类型就是它；"
            f"查询层在编译期按它归一化字面量，正常路径不该走到这里）")

    def _scan_all(self, name: str, column: str, low_key: str | None,
                  high_key: str | None, limit: int | None = None) -> list:
        """没有索引时的全表扫。**按索引序排**，好让两条路的结果逐条对得上。

        `low_key=None` = 无下界（`scan_index(low=None)`）。`limit` 只能在**排完之后**截：
        全表扫本身不产生索引序，先停就只能是「前 N 条行号」——那不是索引序的前 N 条
        （会静默给出错序）。所以这一支**不会**因为 `limit` 少读一行，这一点如实登记。
        """
        seg = self._rows_of(name)
        found = []
        for row_id in range(len(seg)):
            row = self._row_at(name, row_id)
            if not row:
                continue
            value = row.get(column)
            if value is None:
                continue
            sort_key = _sort_key(value, where=f"{name}.{column}")
            if (low_key is None or low_key <= sort_key) and \
                    (high_key is None or sort_key < high_key):
                found.append((sort_key, _id_part(row[PK_COLUMN]), row))
        found.sort(key=lambda item: (item[0], item[1]))
        if limit is not None:
            found = found[:limit]
        return [(EntityKey(name, row[PK_COLUMN]), row) for _key, _src, row in found]

    def _row_at(self, kind: str, row_id: int) -> dict:
        """读一行。**一次调用算一次取数动作**（`row_reads` 的判据就在这里）。

        墓碑行返回 `{}`（不是抛错）：索引里可能还有指向它的旧项，那是一种「删过了」，不是「文件坏了」。调用方一律用 `if not row` 判它。
        """
        self.row_reads += 1
        blob = self._rows_of(kind).read(row_id)
        return fastjson.loads(blob) if blob else {}

    # ------------------------------------------------ 行段的共用读口（M1 / M2）

    def _check_row_segment_shape(self, kind: str, segment=None, *, where: str) -> None:
        """行段的**形状门**：提交过的行必须读得到，否则 `Corrupt`。

        与墓碑那半边同一形状（`.del` 短于提交长度 ⇒ `Corrupt`）：提交点里记着这个 kind 有 N 个已提交版本行，盘上的段却不够 N 行 ⇒ **读不到就不能编**（spec-1 §10.1）。不加门的话 `RowSegment.read_raw()` / `death_seq_of()` 会抛 `IndexError`，用户看到的是 Traceback，而那句话把「库坏了」报成「行号越界」。

        ## 两层，都能挡住「读不到」，第二层更准

        1. **O(1) 字节门**（永远先做）：`lengths['<kind>.rows']` 为 `want > 0` 时，盘上那份文件**必须在**、且**不短于** `want`——短了就是「提交过的字节不见了」。不解析、不建文件，`get_row()` 那种热路径付得起（一次 `stat`）；
        2. **行数门**（`segment` 不是 `None` 时）：`len(segment) >= committed_rows[kind]`。字节够而记录不够只有这一层看得出来。

        `segment=None` 表示**调用方手上没有现成段**（`get_row()` 的 O(1) 路径）——那时只做第一层。`where` 只用来把「是谁要读」写进消息（六个读口共用这一句，不各写一份措辞）。

        ⚠️ 门只判「**段比提交点短**」，不判「`row_id` 越界」：健康库上传一个越界行号仍然是 `IndexError`（与 `RowSegment` 同一条行号契约）。

        ## 每段只验一次（`_shape_ok`）

        这道门在 `get_row()` 上**每行**都要过一遍，而它每次付 `is_file()` + `stat()` 两次系统调用：小库
        `mm-workspace --members`（13,910 行）实测 **2.15 s**，占整条命令的 73%。系统调用问的是同一个问题
        （「提交点说的那些字节还在吗」），答案只在**提交点前进**、**段文件长度变了**（换段/回滚/外部换文件）
        或**段对象换了长度**（行数门）时才可能变——所以缓存键是 `(kind, 提交长度, committed_rows)`，
        与「门判的是哪两个数」逐字同源：提交点一动键就变，`_forget_read_caches()` 再整份清空。

        **只记住「验过、通过了」**：坏的段仍然在**第一次**读到时报 `Corrupt`（同一个提交点里的第二次读不再重复
        付那两次 `stat`，这是被接受的代价——外部在会话中途截短/删掉段文件，与 `_check_committed_tombstones_readable`
        那一格「不做跨调用缓存」的差别如实登记在这里：那道门每次 `get_row` 都重验，这道门每个提交点验一次）。
        """
        committed = self._committed.committed_rows.get(kind, 0)
        name = f"{kind}{ROW_SUFFIX}"
        want = self._committed.lengths.get(name, 0)
        verified = self._shape_ok.get(kind)
        if verified == (want, committed):
            # 这个提交点下**两层都已经验过**：不再碰盘，也不再数行。
            return
        if want or committed:
            path = self.path / name
            try:
                st = os.stat(path)
            except OSError:
                st = None
            # **一次 `stat` 出两个答案**（在不在、多长）：`is_file()` + `stat().st_size` 是两次系统调用，而这道门
            # 每次 `get_row` 都过一遍。非普通文件（目录 / 设备）按「整份不在」处理——与 `Path.is_file()` 同一个判据。
            if st is None or not stat_module.S_ISREG(st.st_mode):
                raise Corrupt(
                    f"CORRUPT：{name} 的提交长度是 {want} 字节、`committed_rows[{kind!r}]` "
                    f"= {committed}，而盘上**整份文件不见了**——**提交过的行不见了**"
                    f"（行段被删掉，或整份被换成了一个空段）。读不到就不能编：{where} 要读的"
                    f"那些版本行不在盘上，当它「这张表还没数据」等于把已提交的行静默藏起来。"
                    f"要接着用必须从备份还原，或从 raw 重建")
            size = st.st_size
            if size < want:
                raise Corrupt(
                    f"CORRUPT：{name} 只有 {size} 字节，而提交点里记着 {want} 字节"
                    f"（`committed_rows[{kind!r}]` = {committed}）——**提交过的行不见了**"
                    f"（行段被截短，或整份被换成了一个空段）。读不到就不能编：{where} 要读的"
                    f"那些版本行不在盘上，继续读只会拿到一个 `IndexError`（把「库坏了」报成"
                    f"「行号越界」）或别处的行。要接着用必须从备份还原，或从 raw 重建")
        if segment is not None and len(segment) < committed:
            rows = len(segment)
            raise Corrupt(
                f"CORRUPT：{kind}{ROW_SUFFIX} 只有 {rows} 行，而提交点里 "
                f"`committed_rows[{kind!r}]` = {committed}——**提交过的行不见了**"
                f"（行段被截短，或整份被换成了一个空段）。读不到就不能编：{where} 要读的"
                f"那些版本行不在盘上，继续读只会拿到一个 `IndexError`（把「库坏了」报成"
                f"「行号越界」）或别处的行。要接着用必须从备份还原，或从 raw 重建")
        # **只在这个提交点两层都过去之后才记**：`segment is None` 的那次只走了字节门，
        # 它不能代表行数门也过了（「字节够而记录不够」只有行数门看得出来）。
        if segment is not None or not committed:
            self._shape_ok[kind] = (want, committed)

    def _row_bytes_of_segment(self, kind: str, segment, row_id: int, *,
                              where: str) -> bytes:
        """从**现成**的只读段取一行的 payload——`read_raw()` 与 `history_of()` 的唯一一处。

        两个公开读口只负责「**从哪拿到段**」，真正落在段上的那一句与**形状门**都在这里：将来在公开读口上加一道门（例如「只读已提交墓碑」）只加在这里，三个调用点自动继承——各写一份的漂移正是这个项目栽过两次的坑。返回值仍是 **payload、不含 4 B 前缀**（spec-1 §5）。
        """
        self._check_row_segment_shape(kind, segment, where=where)
        return segment.read_raw(row_id)

    def _row_death_of_segment(self, kind: str, segment, row_id: int, *,
                              where: str) -> int | None:
        """从**现成**的只读段取一行的 `death_seq`——`row_dead_seq()` 与 `history_of()` 的唯一一处。

        与 `_row_bytes_of_segment()` 分开两个函数（而不是合一个）：`read_raw()` 是**绕过墓碑**的读口，不许因为「顺手取一下 death」而去碰墓碑那一半的字节/门。
        """
        self._check_row_segment_shape(kind, segment, where=where)
        return segment.death_seq_of(row_id)

    def read_raw(self, kind, row_id: int) -> bytes:
        """读 `kind` 行段里第 `row_id` 行的**载荷**（spec-1 §5）：**绕过墓碑**。

        ## 口径

        * 返回 **payload**，**不含**那 4 B 长度前缀（spec §13 的摘要是对 payload 做的 sha256；前缀算进去会多 4 字节）；
        * 死行的字节永在 ⇒ 这里照样读得出来（`get_row` / `_row_at` 对墓碑行返回 `None` / `{}`，那正是 `AS OF` 不能走它们的理由）；
        * 越界 ⇒ `IndexError`（与 `RowSegment.read_raw()` 同一条行号契约）；
        * **段比提交点短 ⇒ `Corrupt`**（不是 `IndexError`）——门在 `_check_row_segment_shape()`；
        * **它不是公开查询入口、不进 CLI**：服务 `AS OF` / `HISTORY` 与派生索引重建的底层读口。

        ## 读口必须 `create=False`（这条最容易踩）

        `_rows_of()` 是 `create=not p.exists()`：在缺段的库上它会**建出一个空段**，而 `RowSegment(create=True)` 还会 **unlink 同名 `.del`** ⇒ 被删掉的行复活。所以这里只借已打开的那个段对象，否则用 `create=False` 现开一个，**绝不**走 `_rows_of()`。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)
        segment = self._rows.get(name)
        if segment is not None:
            return self._row_bytes_of_segment(
                name, segment, row_id, where=f"read_raw 的 {name}")
        path = self.path / f"{name}{ROW_SUFFIX}"
        segment = RowSegment(path, create=False)
        try:
            return self._row_bytes_of_segment(
                name, segment, row_id, where=f"read_raw 的 {name}")
        finally:
            segment.close()

    # ------------------------------------------------------------ 可见性水位（spec-1 §10.1）

    def read_committed(self) -> "ReadState":
        """**默认读**：只看提交点（spec-1 §10.1）。

        事务进行中**可用且不抛错**：行按 `lengths['<kind>.rows']` 截、墓碑按 `lengths['<kind>.rows.del']` 截（墓碑的写点也在提交之前），向量的口径由 `_committed_vector_live_rows()` 提供。本批已追加的行**不出现在** `keys()` 里，但它们的数量报进 `uncommitted_rows`（**不是布尔**）。

        ⚠️ 它是**读数**（调用那一刻的水位），不是跟着提交点走的活视图：要活视图用 `read_at(seq)`，两者不共用缓存。

        ⚠️ **「不抛错」指事务状态与水位算术**：`committed_rows` 与行段对不上时本口**不抛**、照算（这一格的一致性由 `verify()` 的 structural 报）；而「行载荷不是 JSON」「墓碑文件比提交长度短/落在记录中间」这类结构性损坏仍报 `Corrupt`——那种字节本就给不出身份或该不该算死。

        ⚠️ **已知代价**：每次调用要对**未驻留**的 kind 现开一次 `RowSegment(create=False)`（`_scan()` 整份文件）并逐行解析；`AS OF` 的段缓存是另一套生命周期，不借过来。库大、调用密时这一格是 O(全部已提交行)/次。
        """
        return self._read_state(include_pending=False)

    def read_uncommitted(self) -> "ReadState":
        """**显式入口**：含本批。

        行取段里**现有的全部记录**、墓碑取段对象里**现有的全部墓碑**，向量取 `vector_live_rows()`——那个口径**保持现状**（`_append_vector` 追加之前必须看得见同一批里刚追加的行）。

        ## 与默认读**同一条**「读不到就不能编」

        它也是**公开入口**：提交点记着 `.del` 的长度、而那段字节读不到（整份缺 / 比提交长度短 / 落记录中间 / 头不对）⇒ 与 `read_committed()` **同一句 `Corrupt`**。不因为「含本批」就降级成乐观读数：一份坏墓碑会让**已提交的删除**在这条路上悄悄复活，而两条公开读口对同一个库给出矛盾的答案。

        ⚠️ 照实说：`src/` 里没有调用者——它是**给调用方/测试用的显式入口**，不是内部写路径的必经口；「暂时没人用」不是它可以编答案的理由。
        """
        return self._read_state(include_pending=True)

    def _read_state(self, *, include_pending: bool) -> "ReadState":
        """两个可见性入口的**同一份**取数（差别只有 `include_pending` 一个开关）。

        ## 水位口径钉在 `committed_rows` 上

            uncommitted_rows = Σ_kind ( rows_in(kind) − committed_rows[kind] )

        * `rows_in(kind)` 是**行段里现有的记录数**（含墓碑行）：它只能从段里数出来，**行是变长的** ⇒ `lengths` 的字节差推不出行数；
        * `committed_rows[kind]` 取自提交点。**不许**改成「本笔 `_pending_versions` 的 Σ n_rows」或任何只看增量表的算法——那样没有事务在飞时恒为 0，而水位恰恰要在「提交点与盘上不一致」时也给出读数。

        它同时**恒等于** `Σ _pending_versions[].n_rows`（同一批行的两个视图）——**不许相加**。

        ## kind 的遍历范围

        `set(_committed.lengths) | set(_pending)` 里以 `<kind>.rows` 结尾的键：只取 `_committed.lengths` 会漏掉「**本笔第一次写的全新 kind**」（它的长度要到提交时才进提交点）。打开段一律 **`create=False`**——读动作建空段会 unlink 同名 `.del`。

        ## `close()` 之后拒绝服务

        段句柄归 store：关库之后再读要么踩到已关闭的句柄，要么新开的句柄再没人关。所以 `close()` 之后统一抛一句「库已关闭」。
        """
        if self._closed:
            raise ValueError(
                "库已关闭：可见性读数用的段句柄归 store，`close()` 之后不能再取数"
                "（重新打开库再读）")
        keys: list[EntityKey] = []
        uncommitted = 0
        for kind in self._visibility_row_kinds():
            # **墓碑先读**：`1 <= want < 4` / 文件短于提交长度 / 整份缺失 这类「提交点说这里有过墓碑，而这段字节读不出来」要先报成
            # `Corrupt`（本口的口径），不能被下面 `RowSegment._load_tombstones()` 的 `UnsupportedFormat` 抢在前面——两个公开入口必须同口径。
            self._check_committed_tombstones_readable(kind)
            dead = None if include_pending else self._committed_dead_rows_of(kind)
            segment, owned = self._row_segment_for_visibility(kind)
            # **行段形状门也在这一处**：两个可见性入口是共用入口，行段被截短或被换掉时要报 `Corrupt`，而不是「少返回几条」
            # （那看起来像「这张表就这么多数据」）。门只有一份实现，`get_row()` 与 `AS OF` 视图调的是同一个。
            self._check_row_segment_shape(
                kind, segment,
                where="read_committed()" if not include_pending else "read_uncommitted()")
            path_name = f"{kind}{ROW_SUFFIX}"
            try:
                rows = 0 if segment is None else len(segment)
                if segment is not None:
                    count = rows if include_pending else self._committed_rows_of(kind, segment)
                    for row_id in range(count):
                        if include_pending:
                            if segment.death_seq_of(row_id) is not None:
                                continue
                        elif row_id in dead:
                            continue
                        row = _row_payload_from_blob(
                            segment.read_raw(row_id), path_name=path_name, row_id=row_id)
                        src_id = row.get(PK_COLUMN)
                        if src_id is None:
                            raise Corrupt(
                                f"CORRUPT：{path_name} 第 {row_id} 行没有 {PK_COLUMN}——"
                                f"行段里每一行都带着身份，缺它就不是这个格式的行")
                        keys.append(EntityKey(kind, src_id))
                uncommitted += rows - self._committed.committed_rows.get(kind, 0)
            finally:
                if owned:
                    segment.close()
        keys.sort(key=lambda key: (key.kind, str(key.src_id)))
        vectors = (self.vector_live_rows() if include_pending
                   else self._committed_vector_live_rows())
        return ReadState(tuple(keys), uncommitted, dict(vectors))

    def _visibility_row_kinds(self) -> list[str]:
        """可见性读数要遍历的 kind（**本笔第一次写的全新 kind 也在里面**）：`set(_committed.lengths) | set(_pending)` 里以 `<kind>.rows` 结尾的键，再按 `self._columns` 滤掉盘上没有 schema 的。"""
        names = set(self._committed.lengths) | set(self._pending)
        out: list[str] = []
        for name in names:
            if not name.endswith(ROW_SUFFIX):
                continue
            kind = name[: -len(ROW_SUFFIX)]
            if kind in self._columns:
                out.append(kind)
        return sorted(out)

    def _row_segment_for_visibility(self, kind: str) -> tuple[RowSegment | None, bool]:
        """可见性读数用的段句柄：返回 `(段, 是否本函数打开的)`；缺段 ⇒ `(None, False)`。

        已经在 `self._rows` 里的段**借用**（行偏移表在 `append` 那一刻就更新了，本批的行也在里面——两个口径各自截）；
        其次是 `self._vis_rows` 里**上一次读路径开过**的那个；否则现开一个 **`create=False`** 的、记进 `_vis_rows`。
        **绝不走 `_rows_of()`**：它会建出空段并 unlink 同名 `.del`。

        ## 为什么要复用（`mm-agg` / `mm-stats` 逐 kind 各问 6 次）

        「开→扫→关」一遍就是一次 `RowSegment._scan()`（大库 6 次实测 0.33 s），而关掉再开读到的是**同一份字节**。
        复用**只有一处需要小心**：读路径开的句柄与写路径开的句柄各记一份行偏移表 ⇒ 写了之后不能再用读路径那份。
        这条由**查找顺序**保证（`self._rows` 先查，而任何一次写都经 `_rows_of()` 把段放进 `self._rows`），
        并由 `_forget_read_caches()` / `close()` **关掉并清空 `_vis_rows`**（提交/回滚之后读路径那份一律作废）。

        ## 为什么**不**放进 `self._rows`

        `get_row()` 的门只做**字节门**，它靠「`self._rows` 里有没有段」决定要不要再做行数门；把读路径开的段塞进
        `self._rows`，`get_row()` 就会开始对一份「字节够、记录不够」的库抛 `Corrupt`——那一条已被
        `test_visibility.py::test_a_committed_rows_count_above_the_segment_is_corrupt_not_a_negative_watermark`
        钉成**已登记的范围**（那种不一致归 `read_committed()` / `verify()`）。所以读路径的句柄有自己的槽。

        第二格的语义不变：**打开的那个现在已经归 store 了**（`_vis_rows`），所以恒为 `False`；两个调用点的
        `if opened: segment.close()` 成了空操作，关闭统一由 `close()` / `_forget_read_caches()` 承担。
        """
        segment = self._rows.get(kind)
        if segment is not None:
            return segment, False
        segment = self._vis_rows.get(kind)
        if segment is not None:
            return segment, False
        path = self.path / f"{kind}{ROW_SUFFIX}"
        if not path.is_file():
            return None, False
        segment = RowSegment(path, create=False)
        self._vis_rows[kind] = segment
        return segment, False

    def _committed_rows_of(self, kind: str, segment: RowSegment) -> int:
        """段里**已提交**的行数（按提交点里 `lengths['<kind>.rows']` 的**字节长度**切出来）。

        缺键就给 **0**（`None` 在本仓读法里常表示「读整份文件」，这里绝不能给 `None`）：提交点里没有 `<kind>.rows` = 一行都没提交。唯一实现：`_ReadAtView._committed_rows_of()` 也转发到这里——两处各写一个循环的话，「按字节截到哪一行」迟早会漂。
        """
        want = self._committed.lengths.get(f"{kind}{ROW_SUFFIX}", 0)
        count = 0
        while count < len(segment) and segment.offset_of(count) < want:
            count += 1
        return count

    def _check_committed_tombstones_readable(self, kind: str) -> None:
        """**O(1) 的形状门**：`lengths['<kind>.rows.del'] > 0` 时，已提交的墓碑字节必须读得到。

        `get_row()` 的活行路径不能为了判断「这个 kind 有没有墓碑」就把整份 `.del` 读一遍（那是相似度查询的热路径）。这里只做三件廉价检查：

        1. 文件**整份不在** ⇒ `Corrupt`（提交点说记过墓碑，而记录读不到 ⇒ 分不出死活）；
        2. `len(文件) < want`（短于提交长度）⇒ `Corrupt`（少读一条墓碑 = 那一行复活）；
        3. `want < 4` 或 `want` 落在记录中间 ⇒ `Corrupt`；前 4 字节不是族头 ⇒ `Corrupt`。

        **不解析记录**：真正需要「哪几行死了」时才走 `_committed_dead_rows_of()`。两处都各自把同一份字节契约验一遍——**不共用解析结果**（共用就得缓存，而缓存会在外部截短 `.del` 时变成「用陈旧状态编答案」）。

        ## 登记：这个门本身是**每次 `get_row` 1–2 次系统调用**（不优化）

        `lengths` 里没有 `.del` 键（多数库）⇒ 零 I/O；删过东西的库 ⇒ 每次 `get_row` 付 `stat()` + `open()` + 读 4 B。**活行也付**，`_hybrid` 的每个候选都调一次 `get_row` ⇒ 每候选一次 open。这是被裁定接受的 O(1)；**不做**文件级缓存/句柄池——缓存会在外部截短 `.del` 时把「读不到」重新变成「陈旧状态」。
        """
        name = f"{kind}{ROW_SUFFIX}{TOMBSTONE_SUFFIX}"
        want = self._committed.lengths.get(name, 0)
        if want == 0:
            return
        path = self.path / name
        if not path.is_file():
            raise Corrupt(
                f"CORRUPT：{name} 的提交长度是 {want} 字节，而盘上**整份文件不见了**——"
                f"读不到已提交的墓碑字节，就分不出哪些行是死是活；当空集处理等于让被删的"
                f"行静默复活（`_recover` 的 `recovered_short` 已记下这条缺字节）")
        header = len(ROW_TOMBSTONE_HEADER)
        if want < header:
            raise Corrupt(
                f"CORRUPT：{name} 的提交长度只有 {want} 字节，连 {header} 字节文件头都"
                f"装不下——提交点说这个文件里有过墓碑，而这段字节读不出一条记录")
        if (want - header) % ROW_TOMBSTONE_RECORD.size:
            raise Corrupt(
                f"CORRUPT：{name} 的提交长度 {want} 落在记录中间，不是 4 字节头 + 若干条 "
                f"{ROW_TOMBSTONE_RECORD.size} B 墓碑的组合")
        size = path.stat().st_size
        if size < want:
            raise Corrupt(
                f"CORRUPT：{name} 比提交长度短（{size} < {want} 字节）——提交过的墓碑字节"
                f"不见了；少读一条墓碑 = 被它删掉的那一行复活")
        with open(path, "rb") as handle:
            head = handle.read(header)
        if head != ROW_TOMBSTONE_HEADER:
            raise Corrupt(
                f"CORRUPT：{name} 的前 {header} 字节不是本族的文件头"
                f" {ROW_TOMBSTONE_HEADER!r}（收到 {head!r}）——这个库该重建")

    def _committed_dead_rows_of(self, kind: str) -> frozenset[int]:
        """`<kind>.rows.del` **已提交那一段**里的行号（先按 `lengths` 截断再数）。

        ## 为什么必须截

        墓碑的写点也在提交之前 ⇒ 段对象的内存台账里**含本笔未提交**的那些；直接问 `is_tombstoned()` / `death_seq_of()` 会把「已删但还没提交」的行从默认读里提前拿走——而 `read_committed` 要的恰恰是「没提交就不算删」。

        ## 口径（残尾一律按**读到的字节数**判，不按 `want`）

        * `lengths` 里没有这个键（`want == 0`）⇒ 0 条（`None` 不给：本仓的 `None` 常表示「读整份文件」）；
        * **盘上文件整份不在、而 `want > 0`** ⇒ `Corrupt`：提交点说这里记着墓碑，而**读不到**那几条记录 ⇒ 分不出哪些行是死是活。当空集处理等于让被删的行**静默复活**，按内存里的旧集合回答则是「用陈旧状态编造答案」。`_recover` 的 `recovered_short` 是**另一个见证**，两个读数不互相替代；
        * **`1 <= want < 4`** ⇒ `Corrupt`：这段字节连文件头都装不下；
        * **`len(blob) != want`**（文件比提交长度短）⇒ `Corrupt`。**残尾必须按 `len(blob)` 算**——按 `want` 算的话，文件截到 14 B（`want=16`）时 `(16−4) % 12 == 0` 会被当成「整好一条」，半条墓碑被静默丢掉；
        * 读到的字节**落在记录中间** ⇒ `Corrupt`（加载一个已存的文件只能拒绝：截掉半条等于吞掉一条墓碑）。正常写路径不可达——`tombstone()` 写完整条之后才 `_note`。
        """
        name = f"{kind}{ROW_SUFFIX}{TOMBSTONE_SUFFIX}"
        path = self.path / name
        want = self._committed.lengths.get(name, 0)
        if want == 0:
            return frozenset()
        if not path.is_file():
            raise Corrupt(
                f"CORRUPT：{name} 的提交长度是 {want} 字节，而盘上**整份文件不见了**——"
                f"读不到已提交的墓碑字节，就分不出哪些行是死是活；当空集处理等于让被删的"
                f"行静默复活（`_recover` 的 `recovered_short` 已记下这条缺字节）")
        header = len(ROW_TOMBSTONE_HEADER)
        if want < header:
            raise Corrupt(
                f"CORRUPT：{name} 的提交长度只有 {want} 字节，连 {header} 字节文件头都"
                f"装不下——提交点说这个文件里有过墓碑，而这段字节读不出一条记录；"
                f"当空集处理等于让被删的行**静默复活**")
        with open(path, "rb") as handle:
            blob = handle.read(want)
        if len(blob) != want:
            raise Corrupt(
                f"CORRUPT：{name} 读到 {len(blob)} 字节（提交长度 {want}）——提交过的"
                f"墓碑字节不见了（与 `_recover` 的 `recovered_short` 是同一件事）；"
                f"少读一条墓碑 = 被它删掉的那一行复活，所以不许按现有长度往下数")
        remainder = (len(blob) - header) % ROW_TOMBSTONE_RECORD.size
        if remainder:
            raise Corrupt(
                f"CORRUPT：{name} 读到 {len(blob)} 字节，不是 4 字节头 + 若干条 "
                f"{ROW_TOMBSTONE_RECORD.size} B 墓碑的组合（残尾 {remainder} 字节）——"
                f"读取入口只有提交点，而截掉半条等于吞掉一条墓碑（被删的那一行会复活）")
        if blob[:header] != ROW_TOMBSTONE_HEADER:
            raise Corrupt(
                f"CORRUPT：{name} 的已提交那一段前 {header} 字节不是"
                f"本族的文件头 {ROW_TOMBSTONE_HEADER!r}（收到 {blob[:4]!r}）——"
                f"它说明这个库该重建（`_recover` 在开库时对整份文件查过同一件事）")
        return frozenset(ROW_TOMBSTONE_RECORD.unpack_from(blob, start)[0]
                         for start in range(header, len(blob),
                                            ROW_TOMBSTONE_RECORD.size))

    # ------------------------------------------------------------ 提交

    def fsync(self) -> None:
        for seg in self._rows.values():
            seg.fsync()
        for idx in self._index.values():
            idx.fsync()
        for seg in self._graph_segs.values():
            seg.fsync()
        for name in self._tracked_names():
            path = self.path / name
            if path.is_file():
                with open(path, "r+b") as handle:
                    handle.flush()
                    os.fsync(handle.fileno())
        manifest = self.path / COMMIT_MANIFEST
        if manifest.is_file():
            with open(manifest, "r+b") as handle:
                handle.flush()
                os.fsync(handle.fileno())

    def close(self) -> None:
        """落盘后关闭（幂等：段与树各自的 close 都是幂等的）。

        **关闭之后 `read_at(seq)` 的视图拒绝服务**：视图持有的只读段句柄归 store，而 close 之后没人再关新开的；不拒绝的话「关库之后用旧视图」会悄悄重开句柄、在 Windows 上挡住目录删除。store 的**其它**入口没有统一的「已关闭」语义，这里只给 `AS OF` 加守卫。

        **放锁在 `finally` 里**：关段/关树/丢视图任何一步抛异常都不能把目录锁留到进程退出——那会让这个进程自己一直占着库（下一次开就是 `BUSY`）。
        """
        try:
            self._closed = True
            # B1：常驻读句柄也在这里关（它与 `_vector_live` 同生共死）。
            if self._vector_fh is not None:
                self._vector_fh.close()
                self._vector_fh = None
            for seg in self._rows.values():
                seg.close()
            # 读路径复用的段句柄（`_vis_rows`）也归 store：不关的话 Windows 上会挡住目录删除/替换。
            for seg in self._vis_rows.values():
                seg.close()
            self._vis_rows.clear()
            self._forget_as_of_caches()
            for idx in self._index.values():
                idx.close()
            for seg in self._graph_segs.values():
                seg.close()
        finally:
            # 关库 = 关掉「开库那次长持」（`release_all` 幂等，也覆盖「事务窗口还开着就 close」）：不还的话这个进程自己会一直占着目录。
            self._txn_lock = False
            self._lock.release_all()

    # ------------------------------------------------------------ 快照（spec-1 §8.1）

    def snapshot(self, target) -> Path:
        """把**当前已提交状态**复制成一个独立目录（spec-1 §8.1），返回快照路径。

        ## 只 link 已封存段，其余 copy

        段文件永远可追加（`SEEK_END`）⇒ 若整库 `os.link`，快照与活库**共享 inode**，活库下一次追加/提交就改到快照的文件；而打开快照时 `_recover` 会按旧的 `lengths` 去 `os.truncate`——截的是**活库的字节**（锁按目录，挡不住）。所以：

        * 已封存的图段 `<关系>.edges`（`GraphSegment.sealed`）**`os.link`**：封存之后这条段不许再加边 ⇒ 它的 inode 内容**不会再变**；
        * 其余所有会追加的文件（`.rows` / `vectors.seg` / `vectors.ids` / `nodes.map` / 两族 `.del` / 版本账 / `commits.log`）**copy 已提交的那一段**（`lengths`）；
        * 封存段的 `.out` / `.in`（CSR）不在提交点里、但也是段的一部分 ⇒ **copy**（不进 `lengths`，不能 link 之后交给 `_recover` 去截）；
        * `idx-*.btree` **显式不拷**：读路径允许没有索引（`_index_if_present`），答案不变；`verify()` 会把缺的索引逐条报出来（`index:<列>`）。

        ## 顺序：`commit.json` **最后**

        提交点是「哪些字节算数」的唯一来源。先拷它会在快照里留下「提交点指向还没拷的字节」的窗口。所以数据文件全部落盘、`SNAPSHOT.json` 标记写好之后，才 `.tmp` + `os.replace` 落 `commit.json`。

        ## 快照以 `recover='report'` 打开（**机械约束**，不是口头约定）

        落一个 `SNAPSHOT.json`（`{'opens_with': 'report'}`）：`__init__` 见到它就**强制** report 并禁写，不依赖调用方记得传 `recover='report'`。

        ## 目标目录：不存在或为空（**不许静默覆盖**）

        非空 ⇒ `ValueError`，一个字节都不写。失败路径（拷贝中途抛异常）**不留半成品**：新建的目录整个删掉，原本就空的目录清回空。

        ## 锁

        **不另取锁**：正常打开的 store 在开库时就长持 `DataDirLock`，快照复用它——再取一把只会叠计数。`self._lock.held` 是「复用」的前提，所以不持锁的 store（例如 report 模式打开的）会被拒绝：那种情况下另一个进程可能正在写源库，拷出来的不是任何一个提交点的一致状态。

        ## 已知边界（登记，不在这里解决）

        * **`snapshot`-of-`snapshot` 拒绝**：快照以 report 打开、不持目录锁，而本方法要求复用的正是那把锁 ⇒ 在快照上再快照会抛 `RuntimeError`；要复制快照请用文件系统复制；
        * **「盘上有、`lengths` 里没有键」的文件按 0 字节拷**（与 `_recover` 的 `want = lengths.get(name, 0)` 同一条规则）：那种状态只来自「绕过对象写盘」或 v1 遗留；
        * `fsync()` 用 `r+b` 打开文件 ⇒ 在**只读介质**上会失败；`snapshot()` **不调它**（目标文件由本方法用 `wb` 新写）。
        """
        if not (self.path / "schema.json").is_file():
            raise ValueError(
                f"这个目录还不是多模型库（没有 schema.json）：{self.path}——"
                f"没有东西可快照")
        if not self._lock.held:
            raise RuntimeError(
                f"这个 store 没有持有目录锁（{self.path}）：`snapshot()` **不另取锁**，"
                f"它复用开库时的那把（spec-1 §10.2 ② / T-j 的裁定）。常见原因是它由 "
                f"recover=\"report\" 打开——那种模式不取锁（只读），快照请从正常打开的"
                f"源库上做")
        target = Path(target)
        created = not target.exists()
        if created:
            target.mkdir(parents=True)
        else:
            if not target.is_dir():
                raise ValueError(
                    f"快照目标已存在且不是一个目录：{target}——快照要么写进一个新目录，"
                    f"要么写进一个**空**目录（不许静默覆盖）")
            if any(target.iterdir()):
                raise ValueError(
                    f"快照目标必须是空目录：{target} 里已经有文件——把快照混进一个非空"
                    f"目录会得到一个「新旧文件混在一起、打不开的库」，也不许静默覆盖")
        try:
            self._write_snapshot(target)
        except BaseException:
            self._clear_snapshot_dir(target)
            if created:
                target.rmdir()
            raise
        return target

    def _write_snapshot(self, target: Path) -> None:
        """`snapshot()` 的正文：拷 `schema.json` → 数据段 → CSR → 标记 → `commit.json`。顺序本身就是判据：提交点**最后**。"""
        # ① `schema.json` 先落：没有它，快照连"这是不是一个库"都说不清。
        self._copy_file(self.path / "schema.json", target / "schema.json")
        # ② 数据文件：**已封存**的图段 link（封存之后不许再加边 ⇒ 内容不会再变），其余拷**已提交的那一段**（`lengths`）。
        #    源库自己缺那份 ⇒ 快照照样缺着，那才是忠实（`recovered_short` 的领域，不在这里替它编）。
        sealed = {segment.path.name: segment
                  for _relation, segment in self._graph_segs.items() if segment.sealed}
        names = sorted(set(self._tracked_names()) | set(self._committed.lengths))
        for name in names:
            source = self.path / name
            if not source.is_file():
                continue
            if name in sealed:
                size = source.stat().st_size
                want = self._committed.lengths.get(name)
                if size == want:
                    try:
                        os.link(source, target / name)
                        continue
                    except OSError:
                        # 跨卷（Windows `EXDEV` / `WinError 17`）或文件系统不支持硬链接：退回 copy。封存段这一刻不可变，两者字节相同。
                        pass
                # **有孤儿尾巴的封存段退回「前缀 copy」**：`.edges` 是定长记录，多出来的字节既不是一条记录、也不在 `lengths` 里
                # ⇒ link 会把它们带进快照，而快照以 report 打开**不截断** ⇒ `GraphSegment._scan()` 当场报「大小不是记录长度的
                # 整数倍」（快照**打不开**）。CSR 是按已提交状态建的，前缀 copy 与它自洽。
                want = 0 if want is None else want
                self._copy_prefix(source, target / name, min(want, size))
                continue
            want = self._committed.lengths.get(name, 0)
            self._copy_prefix(source, target / name,
                              min(want, source.stat().st_size))
        # ③ 封存段的 CSR：段的一部分、但不在 `lengths` 里 ⇒ copy（不能 link 之后指望 `_recover` 去截：report 模式不截）。
        for _name, segment in sorted(sealed.items()):
            for csr_path in (segment.out_path, segment.in_path):
                if csr_path.is_file():
                    self._copy_file(csr_path, target / csr_path.name)
        # ④ 标记必须在 `commit.json` **之前**：见到提交点的读者一定能见到标记（否则缺省的 truncate 打开会截掉共享 inode 的活库字节）。
        self._write_marker(target)
        self._fsync_dir(target)
        # ⑤ 提交点**最后**，且用 `.tmp` + `os.replace`（同盘 rename 是原子的）。
        self._copy_atomic(self.path / COMMIT_MANIFEST,
                          target / COMMIT_MANIFEST)
        self._fsync_dir(target)

    @staticmethod
    def _copy_prefix(source: Path, destination: Path, n_bytes: int) -> None:
        """把 `source` 的前 `n_bytes` 字节拷成一个**新文件**并 fsync。"""
        with open(source, "rb") as reader, open(destination, "wb") as writer:
            remaining = n_bytes
            while remaining > 0:
                chunk = reader.read(min(remaining, 1 << 20))
                if not chunk:                    # 源文件比提交长度还短：拷到哪算哪
                    break
                writer.write(chunk)
                remaining -= len(chunk)
            writer.flush()
            os.fsync(writer.fileno())

    @staticmethod
    def _copy_file(source: Path, destination: Path) -> None:
        with open(source, "rb") as reader, open(destination, "wb") as writer:
            shutil.copyfileobj(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())

    @classmethod
    def _copy_atomic(cls, source: Path, destination: Path) -> None:
        temporary = destination.with_name(destination.name + ".tmp")
        try:
            cls._copy_file(source, temporary)
            os.replace(temporary, destination)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    @staticmethod
    def _write_marker(target: Path) -> None:
        temporary = target / (SNAPSHOT_MARKER + ".tmp")
        text = json.dumps({"opens_with": "report"}, ensure_ascii=False, indent=1) + "\n"
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target / SNAPSHOT_MARKER)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    @staticmethod
    def _fsync_dir(path: Path) -> None:
        """把目录项压到盘上（POSIX）；Windows 不允许 open 目录，跳过。"""
        try:
            handle = os.open(path, os.O_RDONLY)
        except OSError:                          # pragma: no cover - 平台相关
            return
        try:
            os.fsync(handle)
        except OSError:                          # pragma: no cover - 平台相关
            pass
        finally:
            os.close(handle)

    @staticmethod
    def _clear_snapshot_dir(target: Path) -> None:
        """失败路径：把快照目录清回空（"要么完整、要么不存在"，不留半成品）。"""
        for path in sorted(target.rglob("*"), reverse=True):
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink(missing_ok=True)

    # ------------------------------------------------------------ 统一提交（spec §4.3）

    def put(self, key, *, row=None, vector=None, _fail_after=None,
            _pause_before_commit=False, _pause_after_commit=False,
            _pause_after_flip=False) -> int:
        """**一次提交 = 一个实体及其全部投影**（spec §4.3）。返回新行的行号。

        ## 顺序（「全在或全不在」的全部内容）

        1. **先把参数全验一遍**，一个字节都不写（列名、向量维度、钩子拼写……）
        2. 每个投影各自**追加到自己的文件**：行段、向量段（`vectors.seg` + `vectors.ids`）
        3. 全部写完 ⇒ **一次提交点**（`commit.json` 的 `os.replace`）
        4. 提交之后才动**派生结构**（B+ 树索引）——索引只能指向提交过的行

        崩在 3 之前 ⇒ 那些字节**不在提交点里**。读取入口只有提交点，所以「半条实体」在读侧不存在：进程内失败当场截掉（`_rollback`），进程被杀则下次打开时截掉（`_recover`）。

        ## 为什么不是「写完一个投影提交一个」

        那样会留下**半条实体**：行在、向量不在。而 I-MODEL 正是为「这种事不该发生」而存在的。

        ## 缺一个投影也是错

        `row` / `vector` 是**必给的**（`identity` 说这个 kind 该有哪些投影就写哪些）：「一次提交 = 全部投影」的另一种读法是「少写一份就不叫一次提交」。要只写关系那一份，走 `put_row`（那条路径不承诺统一提交）。

        `_fail_after` / `_pause_before_commit` / `_pause_after_commit` / `_pause_after_flip` 是**测试钩子**，四个都是默认值时才走正常路径（四个都当场校验：拼错的钩子会**静默地什么都不炸**）。`_pause_after_flip` 停的位置是「提交点已翻、`_apply_row_work()` 还没跑」。

        **这一笔的写那一半在 `_write_entity()` 里**：批提交（`put_many`）与它共用同一个函数，差别只在「提交点换几次」。
        """
        stages = ("row", "vector")
        self._check_write_hooks(_fail_after, stages, _pause_before_commit,
                                _pause_after_commit, _pause_after_flip)
        values = self._check_put(key, row, vector)
        self._begin()
        try:
            row_id, old_rows, handles = self._write_entity(key, row, values, _fail_after)
            self._before_commit(_pause_before_commit)
            self._commit_atomically()
        except BaseException:
            self._rollback()
            raise
        self._after_flip(_pause_after_flip)     # ← 必须在 except 之外（D-17）
        self._apply_row_work(key, row_id, old_rows, handles)
        self._after_commit(_pause_after_commit)
        return row_id

    def _check_put(self, key, row, vector) -> list | None:
        """`put` 的形状与值校验：**一个字节都不写**，返回归一后的向量（没有就是 `None`）。

        抽出来是为了 `put_many` 能**逐项按同一个口径**验——批里的每一项都是一个 `put`，校验抄第二份的话两份迟早分叉（表现是「批里的那条路少验了一样东西」，静默）。

        **维度那一条是按「当下」那个维度验的**：同一个批里两套维度必须当场红，否则第二条向量的字节数按第一套算，读出来是**别人的向量**。
        """
        if key is None:
            raise ValueError("put 的 key 不能是 None（没有身份的实体写不进任何投影）")
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"put 的 key 必须是 EntityKey（身份由 `identity` 归一），"
                f"收到 {type(key).__name__}：{key!r}")
        expected = expected_projections(key.kind)
        if ROW_PROJECTION not in expected:
            raise ValueError(
                f"{key.kind} 没有行投影（`identity` 说它该有的是：{', '.join(expected)}）——"
                f"边是图模型里的实体，请用 put_edge（spec §4.4）")
        if row is None:
            raise ValueError(
                f"put 是『一个实体及其全部投影』的入口，{key.kind} 的行投影不能缺——"
                f"要只写关系那一份请用 put_row（那条路径不承诺统一提交）")
        if not isinstance(row, dict):
            raise ValueError(f"put 的 row 必须是 dict，收到 {type(row).__name__}：{row!r}")
        values = None
        if VECTOR_PROJECTION in expected:
            if vector is None:
                raise ValueError(
                    f"put 是『一个实体及其**全部**投影』的入口：{key.kind} 该有向量投影，"
                    f"少了它这一次提交就是半条实体（I-MODEL 会把这条报成缺口）——"
                    f"要只写关系那一份请用 put_row")
            values = _check_vector(vector, where=f"{key.kind} 的向量")
            dim = self._current_dim()
            if dim is not None and dim != len(values):
                raise ValueError(
                    f"{key.kind} 的向量有 {len(values)} 维，而这个库的向量空间是 {dim} 维"
                    f"（第一条向量定的，spec §5.1）——两套维度的向量混在一个空间里，"
                    f"距离算出来是错的而不报错")
        else:
            if vector is not None:
                raise ValueError(
                    f"{key.kind} 在源数据里不可向量化（`identity.VECTORIZABLE`），"
                    f"给它写向量是接错线：{vector!r}")
        return values

    def _write_entity(self, key, row, values, _fail_after) -> tuple[int, list, list]:
        """`put` 的**写那一半**（三个投影各自追加、**墓碑也在这一步写下**，不提交）。

        返回**提交之后**才该做的那三样：`(行号, 要记死的旧行 [(行号, 旧载荷)], 要写的索引项)`——索引是派生结构，它只能指向**提交过**的行。

        **旧行必须在追加之前算**：没有主键索引时 `_row_ids_of` 是全表扫，追加之后它会把刚写下的这一行也算成「旧的」。批提交里这句话更强：它还要看得见**本批**刚追加的行，否则同一身份在一批里写两次会留下两行活行。

        ## 墓碑为什么在**提交之前**

        墓碑写在 `_apply_row_work`（提交之后）的后果是**复活窗口**：「提交已换、墓碑未写」时同一身份**两行活行**；而 `.del` 一进 `lengths`，墓碑再写在提交之后还会被下一笔 `_begin()` 的 `_drop_orphan_tails()` 截走。

        **旧载荷必须在墓碑之前读下来**：`tombstone()` 之后 `_row_at()` 读到的是 `{}` ⇒ 提交之后 `_unindex_row` 就不知道该从哪些索引里下掉旧项的键。索引更新**不能**挪到提交之前：崩在提交前会留下「索引里没有活行」的库。
        """
        columns = self._columns_of(key.kind)
        payload = self._row_payload(key, row, columns)
        # 索引键/控制字符校验**先于追加**：`_rollback` 只截 `self._pending` 里记过的文件，而 `_note(行段)` 在追加之后 ⇒ 追加之后才炸会留下一条**没记账的孤儿行**。
        version_key = _version_index_key(key.kind, key.src_id)
        entries = self._index_entries(key, payload)
        old_ids = self._row_ids_of(key)
        handles = [(column, self._index_for_write(key.kind, column), index_key)
                   for column, index_key in entries]
        # **版本行登记在 `_note(行段)` 之前**（两个变异体的锚点都从 `_note` 开始）。落盘在 `_before_commit()`，提交之前。
        row_id = self._rows_of(key.kind).append(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        self._register_version(key, row_id, version_key)
        self._note(f"{key.kind}{ROW_SUFFIX}")
        # **旧载荷先读**（墓碑一写，`_row_at` 就返回 `{}` 了——见 docstring）。
        old_rows = [(old, self._row_at(key.kind, old)) for old in old_ids]
        for old, _payload in old_rows:
            self._rows_of(key.kind).tombstone(old, self._pending_seq)
            self._note(self._rows_of(key.kind).del_name)
        self._pending_row_ids.setdefault(key, []).append(row_id)
        self._fail_now("row", _fail_after)
        if values is not None:
            self._append_vector(key, values)
            self._fail_now("vector", _fail_after)
        return row_id, old_rows, handles

    def _apply_row_work(self, key, row_id, old_rows, handles) -> None:
        """提交**之后**才动派生结构；内存墓碑已经在提交之前写完了。

        批提交里**必须按操作的顺序**逐项调用它：同一个身份在一批里写两次时，第二项要先把第一项那一行从索引里下掉、再写自己的索引项——顺序反过来索引里**两条都留着**，而按主键查会拿到旧的那条。

        `old_rows` 是 `(行号, 旧载荷)`：旧行**已经在提交之前被记成死的**，那时 `_row_at()` 读不到它了 ⇒ 载荷是写墓碑**之前**读下来的。
        """
        for old, payload in old_rows:
            self._unindex_row(key, old, payload)
        for _column, index, index_key in handles:
            index.put(index_key, row_id)

    def put_edge(self, relation, src, dst, *, _fail_after=None,
                 _pause_before_commit=False, _pause_after_commit=False,
                 _pause_after_flip=False) -> int:
        """一条边 = **一次提交**（spec §4.4）。返回边号。

        边的两个投影是「边记录」与「两个端点的节点号」（`nodes` 映射段），两者在同一次 `commit.json` 里换上去，所以**出邻接与入邻接同时可见**：它们不是两份拷贝，而是同一条记录的两个方向。端点收 `EntityKey` 或源数据里的 `user_id` 字符串（归一在入口做一次）。

        **`put_edge` 没有墓碑**（只 `add_edge` + `_note`）：这里不负责「删旧边」——那是行为变更。边墓碑唯一的来源是 `delete_many`。
        """
        self._check_write_hooks(_fail_after, ("node", "edge"),
                                _pause_before_commit, _pause_after_commit,
                                _pause_after_flip)
        kind = self._edge_kind(relation)
        first_key = _as_user_key(src, where="边的起点")
        second_key = _as_user_key(dst, where="边的终点")
        self._begin()
        try:
            edge_id = self._write_edge(relation, kind, first_key, second_key, _fail_after)
            self._before_commit(_pause_before_commit)
            self._commit_atomically()
        except BaseException:
            self._rollback()
            raise
        self._after_flip(_pause_after_flip)
        self._after_commit(_pause_after_commit)
        return edge_id

    def _write_edge(self, relation, kind, first_key, second_key, _fail_after) -> int:
        """`put_edge` 的**写那一半**（边记录 + 两个端点的节点号，**不提交**）。

        批提交与它共用：一个批里 N 条边只换一次提交点（真库的提交点成本有**两半**，边那一半 4115 笔，`O(E×N)` 的现场就在这里）。
        """
        segment = self._edge_segment(relation, create=True)
        first = self._node_for(first_key)
        second = self._node_for(second_key)
        self._fail_now("node", _fail_after)
        edge_id = segment.add_edge(first, second, kind=kind)
        self._note(segment.path.name)
        self._fail_now("edge", _fail_after)
        return edge_id

    def _check_delete_shape(self, operations) -> list:
        """校验批的形状（**全部校验先于写盘** ✓，与 `_check_batch_shape` 同一条纪律 ✓）。"""
        if not isinstance(operations, (list, tuple)):
            raise ValueError(
                f"delete_many 要的是一串操作（列表/元组），收到 {type(operations).__name__}："
                f"{operations!r}——不给列表的后果是它把一串字符当成很多个 key")
        out = []
        for item in operations:
            if isinstance(item, DeleteOp):
                out.append(item)
            elif isinstance(item, EntityKey):
                out.append(DeleteOp(item))
            else:
                raise ValueError(
                    f"批里只能是 DeleteOp 或 EntityKey，收到 {type(item).__name__}：{item!r}")
        return out

    def _incident_edges_of(self, key: EntityKey) -> list:
        """与这个实体相连的**活边**：`[(边段, 边号), …]`——删实体时要一起带走的那批。

        **返回边段本身，不只返回边号**：一个库可以有多张边段（一个关系一张），而「边号」只在各自的段里有意义 ⇒ 只带边号出去，回来时就不知道该去哪一段删。

        「顺手删掉行、把边留着」那条错路不必靠拒绝来挡：留着悬空边会让图投影指向已删实体，而 `verify()` **不查这个** ⇒ 静默不一致。
        """
        node = self.node_of(key)
        if node is None:
            return []                   # 这个实体压根没进图 ⇒ 不可能有边 ✓
        out = []
        for relation in self.edge_relations():
            segment = self._edge_segment(relation, create=False)
            if segment is None:
                continue
            for edge_id in segment.incident_edges(node):
                out.append((segment, edge_id))
        return out

    def delete_many(self, operations, *, _fail_after=None,
                    _pause_before_commit=False) -> list[int]:
        """删掉一批实体：**一个提交点**，行与向量两个投影一起下掉。返回每个实体删掉的行数。

        返回 `0` 表示「这个实体本来就不在」——**幂等**，与 `put` 的「写第二遍是换掉」同一套语义。

        `_pause_before_commit` 是**测试钩子**（`False` 是正常路径）：停在「墓碑都写下去了、提交点还没翻」那一格。它与 `_fail_after` 互斥，拼错/给非布尔都会在**写盘之前**当场报错。

        ## 顺序（墓碑写在提交**之前**）

        1. **全部校验先于写盘**：钩子形状、kind 存在、批的形状；
        2. `_begin()` 开一笔事务；
        3. **提交之前**：把每个实体的**活向量行号**写进 `vector_dead.log`（20 B `<IQQ>`，同一笔里对同一行幂等）并记进 `_pending_dead`；把**两族墓碑**（行 `<段名>.rows.del` + 边 `<关系名>.del`）写下去并 `_note` 它们的长度——这是提交前写点里最容易漏的一处；
        4. **一次 `_commit_atomically()`**——唯一的提交点；
        5. **提交之后**才下索引项（索引只能指向**提交过**的行）。

        ## 为什么删路径的墓碑必须在提交之前

        `.del` 一进 `_tracked_names()`，删路径若把墓碑写在提交之后、又从不 `_note`：`_begin() → _drop_orphan_tails()` 与重开时的 `_recover` 会取到 `want = lengths.get(del_name, 0) = 0` ⇒ **整个 `.del` 被截成 0 字节** ⇒ 行**复活**。所以「`.del` 进 `lengths`」「每次追加后 `_note`」「写点前移」是同一件事的三半，不能拆开。

        ## 旧载荷为什么在校验阶段就读下来

        `tombstone()` 一写，`_row_at()` 对那一行就返回 `{}`；而索引项必须在**提交之后**才能下掉。所以 `plans` 里存的是 `(行号, 旧载荷)`——否则 `_unindex_row` 读到 `{}` 会静默地什么都不下掉，索引每删一行就长一条。

        ## 它会带走的东西

        `[实体自己的行 + 向量]` **和** `[与它相连的边]`（边有墓碑之后才可能）。

        ## 一件没做的事（如实说）

        **它不级联**——删一个用户不会顺带删他的回答。级联是**上面一层**的事，这一层只负责「把一个实体干净地下掉」：级联规则会变，而「怎么删一个实体」不会，混在一处的话改规则就得动引擎的写路径。
        """
        self._refuse_write("删除（`delete_many`）")
        self._check_write_hooks(_fail_after, ("vector",), _pause_before_commit, False)
        ops = self._check_delete_shape(operations)
        plans = []
        for op in ops:
            key = op.key
            self._columns_of(key.kind)              # kind 不存在 ⇒ 这里就抛 ✓
            edges = self._incident_edges_of(key)    # 关联边：一起带走 ✓（校验阶段只**收集** ✓）
            rows = []                               # (行号, 旧载荷)：载荷必须在墓碑之前读 ✓
            for row_id in self._row_ids_of(key):
                payload = self._row_at(key.kind, row_id)
                if payload:                         # 墓碑行（`_row_at` 返回 `{}`）不算 ✓
                    rows.append((row_id, payload))
            vec = self.vector_live_rows().get(key)
            plans.append((key, rows, vec, edges))

        if not any(rows or vec is not None or edges
                   for _key, rows, vec, edges in plans):
            return [0] * len(plans)                 # 一个都不用改 ⇒ **不写提交点** ✓
            # （提交点是**读数**：`calls['commits']` 数它 ⇒ 空提交会让那个读数虚高）

        self._begin()
        try:
            # 向量：镜像 `_append_vector` 的「旧行记死」（含增量维护缓存那一步）
            for key, _rows, vec, _edges in plans:
                if vec is None:
                    continue
                self._kill_vector_row(vec, self._born_seq_of_vector_row(vec))
                if self._vector_live is not None and key in self._vector_live:
                    del self._vector_live[key]
            # **两族墓碑写在提交之前**（spec-1 §3.2 ③ 的第三处；每次追加后 `_note`）。
            for key, rows, _vec, edges in plans:
                for row_id, _payload in rows:
                    self._rows_of(key.kind).tombstone(row_id, self._pending_seq)
                    self._note(self._rows_of(key.kind).del_name)
                for segment, edge_id in edges:
                    segment.tombstone_edge(edge_id)
                    self._note(segment.del_name)
            self._fail_now("vector", _fail_after)
            # **删也是一笔提交**：它换提交点、吃掉一个 `seq`，所以必须走与其它四个写入口同一段提交前管线（版本账 +
            # `commits.log` 那 16 B + `_fsync_pending`）。绕过它的后果不是报错：① 那一行时间戳**缺失** ⇒「行数 == 提交次数」
            # 对不上（用例级）；② 若那一笔正好是**最后一笔** ⇒ `max(seq) != head`，**下次开库直接 `Corrupt`**（删在中间则仍成立）。
            self._before_commit(_pause_before_commit)
            self._commit_atomically()
        except BaseException:
            self._rollback()
            raise

        # 提交之后才动派生结构：旧载荷是校验阶段读下来的（墓碑已经把它们藏了）。
        out = []
        for key, rows, _vec, _edges in plans:
            for row_id, payload in rows:
                self._unindex_row(key, row_id, payload)
            out.append(len(rows))
        return out

    def put_many(self, operations, *, _pause_after_flip: bool = False) -> list[int]:
        """**一批操作共享一次提交点**（spec §4.6.1）。返回每一项的号（行号 / 边号），按序。

        ## 语义：原子单元仍然是**一个实体**，变的只是粒度

        `put` / `put_row` / `put_edge` 的语义一个字不变；补的是**提交点的粒度**：一批 N 个实体（**+ M 条边**）只换一次 `commit.json`。真库尺度上这是 11525 笔提交 → 2 笔，而**装载场景下批量原子严格更强**（要么全进要么全不进）。

        ## 接口形状：异质操作列表

        `operations` 里每一项是 `PutOp` / `RowOp` / `EdgeOp`（分别与 `put` / `put_row` / `put_edge` 同形）。**一个批必须能同时装实体与边**：只批实体的话边那一半仍要付 4115 笔，而 `O(E×N)` 的现场恰恰在边那条路上。

        ## 三条判据（缺一条都会被错实现过掉）

        1. **一批之内**：N 个实体 + M 条边 ⇒ **提交点只换一次**。只断「数据对了」是不够的——一个「逐个提交」的实现照样全绿，而它正是要消灭的东西；
        2. **中途失败 ⇒ 全不在**：炸在第 k 项 ⇒ 前面 k-1 项写下的字节**全部截回去**、索引里一条都不留；
        3. **批里同一个身份写两次 ⇒ 提交后行段恰好一行活行、向量投影恰好一行活行、这个身份只分配一个节点号**。三条是同一件事：**这一批自己写过的东西，这一批自己要看得见**（`_pending_row_ids` / `_pending_vector_rows` / `_pending_node_keys`）。

        ## 校验的时机（为什么不是「全部先验完再写」）

        钩子拼写与操作形状**全部先于任何写盘**；而**每一项的值**是在**轮到它的时候**按同一个 `put` / `put_row` / `put_edge` 口径验的：形状先验 ⇒ 一个「根本不是批里能装的东西」的输入不会让前 k-1 项白写一遍；值按序验 ⇒ 第 k 项那个坏输入**真的**炸在「前 k-1 项已经写下去」之后，于是「中途失败 ⇒ 全不在」量的是**回滚**，不是「什么都没写」（后者对一个错实现也恒真）。

        空批**一次提交都不换**（返回 `[]`）：一次「什么都不换」的提交点会白白写一次 `commit.json`，还会让「提交次数」这个读数虚高一条。

        `_pause_after_flip` 是**整批**的测试钩子：它停在「那一笔**唯一的**提交点已翻、`_apply_row_work` 循环还没跑」之后——与 `put` / `put_edge` 的钩子同一格。
        """
        self._refuse_write("批提交（`put_many`）")
        ops = self._check_batch_shape(operations, _pause_after_flip)
        if not ops:
            return []
        self._begin()
        try:
            ids: list[int] = []
            works: list = []
            for op in ops:
                if isinstance(op, EdgeOp):
                    ids.append(self._write_edge(
                        op.relation, self._edge_kind(op.relation),
                        _as_user_key(op.src, where="边的起点"),
                        _as_user_key(op.dst, where="边的终点"), op.fail_after))
                    works.append(None)
                    continue
                if isinstance(op, RowOp):
                    row_id, old_rows, handles = self._write_row_only(
                        op.key, op.row, op.fail_after)
                else:
                    row_id, old_rows, handles = self._write_entity(
                        op.key, op.row, self._check_put(op.key, op.row, op.vector),
                        op.fail_after)
                ids.append(row_id)
                works.append((op.key, row_id, old_rows, handles))
            self._before_commit(False)
            self._commit_atomically()
        except BaseException:
            self._rollback()
            raise
        # **提交点已翻、派生结构还没动**——`_pause_after_flip` 停在这唯一的一格。
        self._after_flip(_pause_after_flip)
        # **提交之后**才动派生结构，且**按操作的顺序**（见 `_apply_row_work`）。
        for work in works:
            if work is not None:
                self._apply_row_work(*work)
        return ids

    def _check_batch_shape(self, operations, _pause_after_flip: bool = False) -> list:
        """批的**形状**校验（先于任何写盘）：每一项都是三种操作之一，钩子拼写都对。

        值（列名、维度、端点是不是一个身份）不在这里验——那三样的口径各自在 `_check_put` / `_write_row_only` / `_write_edge` 里，批里逐项按序走同一份，抄第二份的话两份迟早分叉。
        """
        if operations is None or isinstance(operations, (str, bytes)):
            raise ValueError(
                f"put_many 的 operations 必须是一个操作序列（PutOp / RowOp / EdgeOp），"
                f"收到 {type(operations).__name__}：{operations!r}")
        ops = list(operations)
        for index, op in enumerate(ops):
            if isinstance(op, PutOp):
                stages = ("row", "vector")
            elif isinstance(op, RowOp):
                stages = ("row",)
            elif isinstance(op, EdgeOp):
                stages = ("node", "edge")
            else:
                raise ValueError(
                    f"put_many 的第 {index} 项不是批里能装的东西："
                    f"{type(op).__name__}：{op!r}——批里装的是 PutOp（一个实体及其"
                    f"全部投影）、RowOp（只写行投影）或 EdgeOp（一条边）")
            self._check_write_hooks(op.fail_after, stages, False, False, _pause_after_flip)
        return ops

    def seal_graph(self, relation: str = "follow") -> int:
        """封存这一段图：从边段构建两份 CSR（spec §5.3）。**之后不许再加边**。

        CSR 是**封存时构建**的派生结构：它一旦在盘上，边段再变就会让两者悄悄不符（查询少几条边而不报错）。
        """
        self._refuse_write("封存图段（`seal_graph`）")
        self._edge_kind(relation)
        segment = self._edge_segment(relation, create=True)
        written = segment.seal()
        self._sync_providers()
        return written

    def _check_write_hooks(self, _fail_after, stages, _pause_before_commit,
                           _pause_after_commit, _pause_after_flip: bool = False) -> None:
        """四个测试钩子的形状校验。**全部先于任何写盘**。

        拼错的钩子会**静默地什么都不炸**——那样「这条用例杀掉了这个变异」就成了空话。

        第 5 个形参 `_pause_after_flip` **必须带默认值**：真正吃到默认值的是 `delete_many`（它按 4 个位置参数调）。`put` / `put_edge` / `_check_batch_shape` 现在都显式传了第 5 个；默认值仍然不能被「顺手删掉」——漏传与没给长得一样，而那正是这类边界最会静默失效的地方。
        """
        if _fail_after is not None and _fail_after not in stages:
            raise ValueError(
                f"_fail_after 只能是 None 或 {', '.join(repr(s) for s in stages)}，"
                f"收到 {_fail_after!r}（它是一个测试钩子）")
        for name, value in (("_pause_before_commit", _pause_before_commit),
                            ("_pause_after_commit", _pause_after_commit),
                            ("_pause_after_flip", _pause_after_flip)):
            if not isinstance(value, bool):
                raise ValueError(
                    f"{name} 必须是 True/False，收到 {type(value).__name__}：{value!r}")
        if _fail_after is not None and (_pause_before_commit or _pause_after_commit
                                        or _pause_after_flip):
            raise ValueError(
                "_fail_after 与 _pause_* 不能同时给：一个是『当场炸掉』、"
                "一个是『停在那里等人来杀』，两个都要就没有确定的语义")

    def _fail_now(self, stage: str, requested) -> None:
        """测试钩子：走到 `stage`（写完那个投影、**提交之前**）时炸掉。

        报错信息里带上**这一笔已经写下去的字节数**：钩子要是被挪到写盘之前，「写完 X 之后炸掉」说的那件事就没发生——而「没发生」与「发生了又回滚」在读侧**长得一模一样**。把这个数报出来，「夹具前提」（这条用例真的走到了它说的那一步）才有判据。
        """
        if requested == stage:
            written = ", ".join(f"{name}={size}" for name, size in sorted(self._pending.items()))
            raise RuntimeError(
                f"_fail_after={stage!r}：写完 {stage} 投影之后、提交之前炸掉"
                f"（这一笔已写：{written or '一个字节都没有'}）（测试钩子）")

    def _before_commit(self, pause: bool) -> None:
        """把这一笔写下的字节压到盘上；`pause=True` 时**在提交之前停住**等人来杀。

        `pause` 的位置就是判据的位置：必须在「字节都写下去了」之后、「提交点换掉」之前——早一步，那条用例证明不了「写了一半」；晚一步，第二条实体已经提交了。

        **版本账与提交时间戳都在 `_fsync_pending()` 之前写**：它们必须在提交之前落盘，回滚/`_recover` 才按 `lengths` 截得到它们。

        ## 硬约束：**每一条提交路径都必须调它**（含 `delete_many`）

        会推进提交点（`head` / `next_seq` 前进、吃掉一个 `seq`）的入口只有**五个**：`put` / `put_row` / `put_edge` / `put_many`（整批一次）/ `delete_many`，**每一个都恰好调它一次**（空批与「无可删」提前返回 ⇒ 0 次）。漏掉任何一条的后果**不是报错**，而是那一笔没有 `commits.log` 时间戳：漏**最后一笔** ⇒ `max(seq) != head`，下次开库 `Corrupt`；漏**中间某笔** ⇒ **只有**行数对不上，而 `max(seq) == head` **仍然成立**。本模块**没有「提交次数」这个第二见证**（`head` 不是次数，允许空洞）⇒ `len == head * 16` 不是格式不变量。

        ## 另外两个写 `commit.json` 的入口**故意**不经过这里

        `create()`（落**空**提交点：`head = 0`、不分配 `seq`）与 `mark_rebuilt()`（只换 `source_commit_seq`，不推进 `next_seq` / `head`）**不是一笔提交** ⇒ 给它们写时间戳会造出一个**从来没有数据的 `seq`**。
        """
        # **压缩段先把缓冲压成块**：_note() 记的是调用那一刻盘上的字节长度，而行段的行
        # 可能还在内存里（攒到 8 KB 才落盘）⇒ 不刷就记账，提交点会记成"只有魔数"，
        # 下次 _recover() 按它把整块截掉、**行全丢**（本机实测复现过：写 3 行、重开 0 行）。
        for segment in list(self._rows.values()):
            if getattr(segment, "_blocked", False):
                segment.flush()
                self._note(segment.path.name)
        self._write_versions()
        self._append_commit_stamp(self._seq_of_this_commit(), int(time.time()))
        self._fsync_pending()
        if pause:
            time.sleep(300)

    def _after_commit(self, pause: bool) -> None:
        """提交**做完了**之后停住（另一个方向的判据：这一边必须"全在"）。"""
        if pause:
            self.fsync()
            time.sleep(300)

    def _after_flip(self, pause: bool) -> None:
        """提交点**已翻**、`_apply_row_work()`（索引）**还没跑**——`_pause_after_flip` 停在这里。

        ⚠️ 它**不在** `put` 的 `try/except` 覆盖范围内（那一段只包到 `_commit_atomically()`）——正因如此，「停在这里被杀」才会留下「提交已换、派生结构没改」的真实状态。

        ⚠️ **墓碑不是在这里之后才写的**：墓碑写点已挪到 `_commit_atomically()` **之前**（`_write_entity` / `_write_row_only` / `delete_many`）。所以停在这一格时墓碑**已经**随提交点一起落盘——「派生结构没改」指的是**索引**，不是墓碑。
        """
        if pause:
            time.sleep(300)

    def _refuse_write(self, where: str) -> None:
        """report 模式（no-truncate）下**任何写入口**都当场拒绝。

        report 模式的契约是「一个字节都不写」：它的 `_recover` 跳过截断，而 `_drop_orphan_tails()` / `_write_commit()` / `seal()` / 建段都会**写盘**。静默降级会让一份快照在被「只读诊断」打开的同时被改掉——所以要钉在**入口**上。
        """
        if self.recover == "report":
            raise ValueError(
                f"这个库是以 recover=\"report\"（只报告 / no-truncate）打开的："
                f"{where} 要写盘，而 report 模式**绝对禁写**（它存在的意义就是不碰"
                f"盘上的字节）。要写请用 recover=\"truncate\"（缺省）打开")

    def _begin(self) -> None:
        """开一次写事务。**一次只能有一笔在飞**（两笔交叉提交说不清谁算数）。

        **接线点②**：进入时进锁（可重入——开库已经长持，这一层只加计数、不碰内核）。还的那一侧在提交（成功）与回滚（失败）两处，各一次、缺一不可。

        **report 模式在这里当场抛**，而且必须是**第一句**：`_drop_orphan_tails()` 会 `os.truncate` 盘上的文件——等它跑完再拒绝，活库的字节已经被截掉了。
        """
        self._refuse_write("开始一笔写事务（`_begin`）")
        if self._pending:
            raise RuntimeError(
                "上一笔写事务还没结束（提交或回滚）——一次只能有一笔在飞")
        self._acquire_lock()
        try:
            self._txn_lock = True
            self._drop_orphan_tails()
            # **整笔提交共用一个号**：一次提交分配恰好一个 `seq`，该次提交写入的每一行都盖同一个。它在**提交那一刻**
            # 才落进提交点，回滚时这次分配作废，下一次 `_begin` 重新取。
            self._pending_seq = self._committed.next_seq
        except BaseException:
            # `_begin` 自己炸了（`_drop_orphan_tails` 会截文件）也要把这次进入还掉：
            # 否则窗口永远开着、下一次 `_begin` 叠成 2、永远回不到基线。
            self._release_txn_lock()
            raise

    def _note(self, name: str) -> None:
        """把 `name` 现在的字节数记成**这一笔要提交的长度**。

        记的是**字节数**而不是「行数」：读取入口要能只按字节切，切出来的才一定是完整的记录（提交点指向半条记录的话，读侧会解出一个语法正确、数值全错的东西）。
        """
        self._pending[name] = (self.path / name).stat().st_size

    def _append_bytes(self, name: str, blob: bytes) -> None:
        """追加字节到一个**投影文件**，并把新长度记进这一笔的待提交长度。

        `buffering=0` 的 raw I/O（与段存储同一条裁定）：Python 的写缓冲是看不见的一层，「以为写下去了」与「真的在盘上」在那层上分不开。

        ## 这里**不**清缓存

        清了的话**每一条**边都要重读一遍整张节点映射表、**每一个**实体都要重读一遍向量身份表 ⇒ `put_edge` 成了 `O(E×N)`（实测：N 条边读 2N 次、解析 ≈2N² 行）。错的不是「缓存会过期」，是**把两件事绑在了一起**：**字节追加 ≠ 提交点变了**，未提交的变化不该去付一次「重读已提交状态」的代价。缓存与增量表只在 `_commit_atomically()` / `_rollback()` 里动，而本批刚追加的那些行由三张增量表对读侧提供。
        """
        path = self.path / name
        with open(path, "ab", buffering=0) as handle:
            handle.write(blob)
            handle.flush()
            os.fsync(handle.fileno())
        self._note(name)

    def _forget_read_caches(self) -> None:
        """丢掉**读侧的缓存**与**本批的增量表**（提交点换了 / 回滚了）。

        ## 谁走增量、谁同生共死（`docs/18` §11.3）

        **提交成功**之后，四份「**已提交**状态」的缓存**不在这里整份丢**：`_vector_ids` /
        `_vector_keys` / `_vector_live` / `_nodes` 由 `_restore_read_caches_after_commit()`
        紧接着按本笔的增量**追加**回去（`list.append` / `dict[k]=v`）。理由是实测：它们是
        写路径上最大的一块重读代价（本次实测，大库：`_committed_vector_ids` 重建 82,719 个
        `EntityKey` ≈ 0.17 s（ids 记录已缓存）～0.30 s（连 ids 一起重解），`nodes.map` 101,990
        个节点 ≈ 0.46–0.53 s），而一次提交对它们只是「末尾多 k 行 / 多 k 个号」。

        **仍然是退化路径**：回滚、外部变更（盘上那四份投影不再是提交点说的那一段）、
        提交号不连号（`new_head != old_head + 1`），以及「增量判不了」的任何一格，都直接
        走这一句——四份一起整份丢，下一次读从盘上重建（判据见 `_read_caches_can_patch()`）。
        **退化永远是安全的；猜一次就可能让行号错位一格。**

        **仍然在这里整份丢、同生共死的**：`_vector_dead` / `_stats` / `_version_log` /
        `_versions` / `_versions_by_key` / `_commits` 六份「已提交」读数、`AS OF` 的两份视图缓存
        （`_as_of_rows` / `_as_of_born`）、`_shape_ok`、读路径的段句柄（`_vis_rows`）、
        以及三张「**本批**追加的」增量表。只丢一半的后果不是报错，而是**读到的行号错位
        一格**——错位的行读出来是**别人的向量**。

        ## `AS OF` 的两份缓存**必须在这里丢**（**正确性**，不是卫生动作）

        视图**不是创建那一刻的快照**：它的每个取数口都按**当时**的提交点切行数、读**当时**的版本账。所以提交点一动，两张表都必须跟着换：

        * `_as_of_rows` 的行偏移表停在**旧长度** ⇒ 按新长度数行时数不到新提交的行 ⇒ **新视图**（`read_at(新 head)`）**静默漏掉**它们；
        * `_as_of_born` 停在**旧表** ⇒ 新提交的行没有 `born` 条目 ⇒ `get_row()` / `all_keys()` 报**假的** `Corrupt`（「没有任何版本区间覆盖」）。

        ⚠️ 用**同一个旧视图**（`seq` 钉住）在提交之后再查是看不出差异的——**差异在新视图那一边**（缓存是 store 级的，新视图会复用它）。

        另外一层是**卫生**：句柄归 store，旧句柄即使答案还对也一直占着文件（Windows 上会挡住替换/删除）。两层理由都在，但第一层才是判据。

        `_vector_ids` / `_vector_dead` 是**两个不同的文件**、两个不同的事实：前者唯一的解析者是 `_committed_vector_records()`，后者唯一的是 `_read_vector_dead()`。`_pending_dead`（本笔死了哪些行）**不在这里清**：它由提交/回滚各清一次，清早了本笔的读侧就看不见刚死的行。

        `_vector_keys` 是 `_vector_ids` 的**派生副本**（`EntityKey` 列表），必须与它同时丢（也只与它同时**追加**）：只动一个会让「行号」与「身份」错开一格，而错开的行读出来是**别人的向量**。

        `_shape_ok`（行段形状门的「已验过」台账）也在这里清：回滚会截短段文件、换掉段对象，**缓存键里只有提交点那两个数**，盘上那份文件被换掉时键可以完全不变。

        `_stats` 是**估计**用的，口径比上面几个松一点——但**失效点必须同一处**，不然会出现「行段已经变了、统计还是上一批的」，而那种不一致没有任何东西会报出来。

        `_version_log` / `_versions` / `_versions_by_key` **不做增量**（这一条原来写成「不在写路径上
        增量维护」，现在要说得更准，因为另外四份**已经**在写路径上增量维护了）：

        * 写路径**根本不读它们**（没有任何写入口要版本账）⇒ 丢掉它们在写路径上的代价是**零**，
          只有「下一个恰好要版本账的读者」才付一次重读（`docs/18` §7.2 记的是改动前的 0.37 s；
          现在开库只做列式解包 + 校验、不物化 `VersionRecord` 也不建 TSV 的 dict，重读降到 ~0.1 s）；
        * 它们每笔追加的是**一整段 run**（不是一行），而 `version_records()` 的物化结果是**元组**
          ⇒ 每笔拼接一次就是 O(总版本行数)，N 笔累积成 **O(N²)**——正是指针 `:3180` 说的那条理由，
          对它仍然成立；`_versions_by_key` 的 dict 同理（每笔重建 = 21 万次 list 分配）。

        `_vector_dead`（每死一行 20 B）、`_commits`（每笔 16 B 的 `{seq: committed_at}`）与
        `_stats` 都属于「重读是按提交点切一小段、代价可忽略」的那一类（大库今天的 `vector_dead.log`
        只有 40 B / 实测 0.2 ms），不值得为它们各养一份增量。**只对实测是瓶颈的那四份做增量**：
        多维护一份就多一个「只丢一半」的错位点。
        """
        self._forget_as_of_caches()
        self._vector_dead = None
        self._pending_node_keys.clear()
        self._pending_vector_rows.clear()
        self._pending_row_ids.clear()
        self._vector_ids = None
        self._vector_keys = None
        self._vector_live = None
        self._shape_ok.clear()
        # 读路径开的段句柄：提交点一动它们的行偏移表就停在旧长度（回滚还会截短文件）⇒ 关掉重开。
        for segment in self._vis_rows.values():
            segment.close()
        self._vis_rows.clear()
        self._nodes = None
        self._stats = None
        self._version_log = None
        self._versions = None
        self._versions_by_key = None
        # `commits.log` 的已提交读数：与 `_versions` 同一套失效纪律——提交点换了，「已提交的时间戳」那一段也跟着换了。
        self._commits = None

    def _restore_read_caches_after_commit(self, previous: "_Committed", kept,
                                          added_vectors: list,
                                          added_nodes: dict) -> None:
        """提交成功之后，把四份**可增量维护**的已提交缓存按本笔的增量装回去。

        调用点在 `_commit_atomically()`：`_forget_read_caches()` 已经把其余缓存整份丢了，
        这里只负责把 `_vector_ids` / `_vector_keys` / `_vector_live` / `_nodes` 接上本笔的
        增量（一律 `list.append` / `dict[k]=v`，**绝不**做元组拼接——那会让 N 笔变成 O(N²)）。

        **退化路径就是上一句**：`_read_caches_can_patch()` 判 False 时这里直接返回，四份留在
        `None`（下一次读按新提交点整份重建），与改动之前的行为逐字相同。回滚根本不走这里
        （`_rollback()` → `_forget_segments()` → `_forget_read_caches()`）。

        ## 为什么先追加到局部引用、成功了才挂回属性

        追加若抛异常（`MemoryError` 之类），属性还停在 `_forget_read_caches()` 留下的 `None`
        上，绝不会留下「盘上有、内存里半份」的状态——旧理由说的那个半态在这里被结构性消掉了。
        """
        ids, keys, live, nodes = kept
        if not any(item is not None for item in kept):
            return                      # 四份都没被物化：没有「末尾」可接，下一次读自己建
        if not self._read_caches_can_patch(previous, kept, added_vectors, added_nodes):
            return                      # 退化：上一次 `_forget_read_caches()` 已经整份丢过
        try:
            seq = self._committed.head
            if ids is not None:
                for key, _row in added_vectors:
                    ids.append({"kind": key.kind, "src_id": key.src_id,
                                "born_seq": seq})
            if keys is not None:
                for key, _row in added_vectors:
                    # 与 `_committed_vector_ids()` 重建时**同一个构造式**（`kind` / `src_id`
                    # 都经过 `EntityKey.__post_init__` 的归一）⇒ 逐条相同。
                    keys.append(EntityKey(key.kind, key.src_id))
            if live is not None:
                # 本批的换行已在 `_append_vector()` 里就地改过它（旧行号进了 `_pending_dead`），
                # 这里按「追加那一刻定下的行号」再写一遍是**幂等复核**，不是第二次事实来源。
                for key, row in added_vectors:
                    live[key] = row
            if nodes is not None:
                # `_NodeMap` 是 frozen dataclass，但里面**两张 dict 可以就地改**（没有拷贝整表：
                # 拷贝就是 O(N)，与整份重建同一个量级）。判过「身份与号都不重复、号正好接在
                # 旧 `nodes_next` 之后」⇒ 与整份重建逐条相同。
                for key, node in added_nodes.items():
                    nodes.forward[key] = node
                    nodes.reverse[node] = key
            self._vector_ids, self._vector_keys, self._vector_live, self._nodes = (
                ids, keys, live, nodes)
        except Exception:               # pragma: no cover - 只可能是内存类失败
            # 半份增量**不挂回属性**（上面那句赋值还没执行）⇒ 下一次读走整份重建。
            return

    def _read_caches_can_patch(self, previous: "_Committed", kept,
                               added_vectors: list, added_nodes: dict) -> bool:
        """四份缓存能不能**原地接上本笔的增量**？判不了 / 有一点不对 ⇒ `False`（整份重建）。

        三条**显式判**（`docs/18` §11.3 列的三种退化情形）：

        1. **提交号连续**：`new_head == old_head + 1`、`new_next_seq == old_next_seq + 1`，
           且这一笔用掉的号就是 `previous.next_seq`。外来的 / 快照还原的提交点允许有空洞
           （`head < next_seq - 1`），那时「这一笔的 `born_seq` 等于哪个号」不再是「旧号 + 1」。
        2. **外部变更**：盘上 `vectors.ids` / `vectors.seg` / `vector_dead.log` / `nodes.map`
           必须**逐份恰好**等于新提交点记的长度，而且 `commit.json` 读回来的 `head` /
           `next_seq` / `nodes_next` 与那四份长度都与内存里的 `self._committed` 一致——
           目录锁只挡「也走这套代码的进程」，别的工具 / 快照还原 / 手工改字节挡不住。
           **同一长度原地改字节查不出来**（没有校验和）——如实登记，这是已知边界。
        3. **增量自洽**：新向量行号必须**正好**从 `len(_vector_ids)` 起连号（`_append_vector`
           用「已提交行数 + 本批行数」算号），新节点号必须**正好**是
           `range(previous.nodes_next, new.nodes_next)`、且身份与号都没在旧表里出现过。

        任何一条不成立、或判的过程中抛异常（判不了）⇒ `False`。**退化整份重建永远是对的**：
        多猜一次就可能让行号错位一格，而错位的行读出来是别人的向量。
        """
        try:
            if previous.head + 1 != self._committed.head:
                return False
            if previous.next_seq + 1 != self._committed.next_seq:
                return False
            if previous.next_seq != self._committed.head:
                return False
            if self._committed.nodes_next < previous.nodes_next:
                return False
            for name in (VECTOR_IDS, VECTOR_FILE, VECTOR_DEAD, NODE_FILE):
                if (self._committed.lengths.get(name, 0)
                        < previous.lengths.get(name, 0)):
                    return False
            if not self._committed_projection_on_disk(self._committed):
                return False
            # `_vector_live` 不需要在这里判：它在写路径上就地维护（`_append_vector` /
            # `delete_many`），本笔提交之后它就是新提交点的活行表，没有「可判的增量」。
            ids, keys, _live, nodes = kept
            if keys is not None:
                # `_vector_keys` 是 `_vector_ids` 的**派生副本**：没有 ids 就没有可接的末尾，
                # 两者长度还必须相同（否则「身份」与「行号」已经错开）。
                if ids is None or len(keys) != len(ids):
                    return False
            if ids is not None and added_vectors:
                rows = [row for _key, row in added_vectors]
                if rows[0] != len(ids):
                    return False
                if rows != list(range(rows[0], rows[0] + len(rows))):
                    return False
            if nodes is not None:
                if list(added_nodes.values()) != list(
                        range(previous.nodes_next, self._committed.nodes_next)):
                    return False
                for key, node in added_nodes.items():
                    if key in nodes.forward or node in nodes.reverse:
                        return False
            return True
        except Exception:                   # pragma: no cover - 判不了就退化
            return False

    def _committed_projection_on_disk(self, committed: "_Committed") -> bool:
        """盘上的提交点与那四份投影，是否**仍然是** `committed` 说的那一段字节。

        这是「外部变更」的判据。只查这四份 + `commit.json`：它们**恰好**是四份缓存的事实
        来源（`vectors.ids` → `_vector_ids` / `_vector_keys`；`vector_dead.log` + `vectors.ids`
        → `_vector_live`；`nodes.map` → `_nodes`）。别的投影被外部动过不影响这四份（它们各自
        的缓存本来就整份丢）。**同一长度原地改字节查不出来**——如实登记，不假装有校验和。
        """
        manifest = self.path / COMMIT_MANIFEST
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            on_disk = _Committed.from_payload(payload, where=str(manifest))
        except (OSError, ValueError):
            return False                    # 读不到 / 读不懂 ⇒ 判不了，退化
        if (on_disk.head != committed.head
                or on_disk.next_seq != committed.next_seq
                or on_disk.nodes_next != committed.nodes_next):
            return False
        for name in (VECTOR_IDS, VECTOR_FILE, VECTOR_DEAD, NODE_FILE):
            want = committed.lengths.get(name, 0)
            if on_disk.lengths.get(name, 0) != want:
                return False
            try:
                size = (self.path / name).stat().st_size
            except OSError:
                size = 0                    # 文件不在 = 0 字节（长度 0 的那一格是合法的）
            if size != want:
                return False
        return True

    def _forget_as_of_caches(self) -> None:
        """丢掉 `AS OF` 的**两份**缓存：只读段句柄与每 kind 的 born 表。

        **唯一失效点**的两个调用方：`close()`（关库）与 `_forget_read_caches()`（提交/回滚）。两份必须一起丢——它们描述的是**同一个提交点**，只丢一份就会出现「half-old/half-new」（行数用新的、born 表用旧的）。`None` 是「这个 kind 没有段文件」的缓存条目（不是句柄）。
        """
        for segment in self._as_of_rows.values():
            if segment is not None:
                segment.close()
        self._as_of_rows.clear()
        self._as_of_born.clear()

    def _born_seq_of_vector_row(self, row: int) -> int:
        """第 `row` 行向量**生下来的那一笔**（`vectors.ids` 里的 `born_seq`）。

        `row` 可能指向**本批刚追加**的一行（它的 ids 记录还不在提交点那一段里）⇒ 直接索引会 `IndexError`；那些行的 `born_seq` 就是 `self._pending_seq`（一笔提交共用一个号）。
        """
        records = self._committed_vector_records()
        if row < len(records):
            return records[row]["born_seq"]
        return self._pending_seq

    def _kill_vector_row(self, row: int, born_seq: int) -> None:
        """把「第 `row` 行向量死在 `self._pending_seq`」追加进 `vector_dead.log`（**提交之前**）。

        记录是 20 B `<IQQ>`（`row:u32 + born_seq:u64 + dead_seq:u64`），**没有文件头**，所以第一笔就是 20 B。直接走 `_append_bytes`：它已经做了 `ab + flush + fsync + _note`，这里**不要**再手工 `_note` 一次（记两次会让提交点里那个长度指错字节）。

        ## 幂等

        同一行在同一笔里被杀两次只写**一条**记录（判据是 `_pending_dead`）。`delete_many` 的 `plans` 在 `_begin()` **之前**快照：同一个 key 在一批里出现两次时，两个 plan 都带着同一个行号进同一笔 ⇒ 不挡就会落下两条一模一样的记录。

        ## 校验先于追加

        「这一行已经死过」的判据必须在**写字节之前**看：放到追加之后，重复的那次已经留下了 20 B 孤儿字节，而 `_rollback()` 只截 `self._pending` 里记过的长度——若那一笔随后提交，多出来的记录会被当成事实。
        """
        if row in self._pending_dead:
            return
        self._pending_dead.add(row)
        self._append_bytes(VECTOR_DEAD,
                           _DEAD_REC.pack(row, born_seq, self._pending_seq))

    def _commit_atomically(self) -> None:
        """**唯一的提交点**：一次 `os.replace` 把「哪些字节算数」整份换掉（spec §4.1）。

        顺序是「数据先落盘、再换提交点」，两条缺一不可：反过来会在崩溃之后留下**一个指向还没落盘的字节的提交点**——那表现成「读到半条 JSON」，比少一行难查得多。

        `committed_rows` 在**本笔**把 `_pending_versions` 逐条累加上去：它与 `lengths` 在**同一个 `os.replace`** 里换上去，所以「这一笔算数」与「这些行算数」不可能只成立一半。累加用的是**本笔**的登记表，而登记表在提交与回滚两处都清——不清的话第二笔会把第一笔再算一遍（对拍立刻红），或者把回滚掉的行也记进事实。
        """
        rows = dict(self._committed.committed_rows)
        for item in self._pending_versions:
            rows[item.kind] = rows.get(item.kind, 0) + item.n_rows
        committed = _Committed(
            lengths={**self._committed.lengths, **self._pending},
            vector_dim=(self._pending_dim if self._pending_dim is not None
                        else self._committed.vector_dim),
            # **`next_seq` 只在这里前进**：这一笔用掉的是提交点里记的「下一个」，随后它自己前进一格。`head` 记的是**这一笔
            # 真的提交掉的那个号**。本模块写出的状态恒差 1（`head == next_seq - 1`）；但 `head` **必须从提交点读**，因为**外来的
            # 或未来的**库可能有空洞（允许 `head < next_seq - 1`）。**不许**用 `next_seq - 1` 代替 `head`。
            next_seq=self._committed.next_seq + 1,
            head=self._committed.next_seq,
            # **`source_commit_seq` 原样带过去**：它不是「当前 head」，只在 `mark_rebuilt()` 里换（不做逐提交更新）。
            committed_rows=rows,
            source_commit_seq=self._committed.source_commit_seq,
            nodes_next=(self._pending_nodes if self._pending_nodes is not None
                        else self._committed.nodes_next))
        self._write_commit(committed)
        previous = self._committed
        self._committed = committed
        # **本笔的增量先抄一份**：`_forget_read_caches()` 会把三张增量表清空，而四份「可增量维护」的
        # 已提交缓存要靠这两段把本笔的行接上去。复制的是**本笔新增的行/号**，不是整表——整表复制
        # 就是 `_forget_read_caches()` docstring 里说的那个 O(N²)（N 笔累积）。
        kept = (self._vector_ids, self._vector_keys, self._vector_live, self._nodes)
        if any(item is not None for item in kept):
            added_vectors = list(self._pending_vector_rows)
            added_nodes = dict(self._pending_node_keys)
        else:
            # 四份都没被物化 ⇒ 没有「末尾」可接；下一次读自己按新提交点建，比先建再追加便宜。
            added_vectors, added_nodes = [], {}
        # **本笔的版本登记表也在这里清**（回滚那一处也清，两处缺一不可）：不清的话下一笔会把**已经提交/已经回滚的**版本行
        # 再写一遍。提交这一路的读侧不需要在这里追加任何东西——`_forget_read_caches()` 会把两份版本账的缓存置空。
        self._pending_versions.clear()
        self._pending.clear()
        self._pending_seq = None
        self._pending_dim = None
        self._pending_dead = set()
        self._pending_nodes = None
        # **提交点换了 ⇒ 除了那四份，其余读缓存与增量表整份丢**（`AS OF` 视图 / 段句柄 / `_stats` /
        # 两份版本账 / `_commits` / `_shape_ok` / 死行表）。**顺序**：必须在 `self._committed = committed`
        # 之后——否则缓存的「已提交」口径会对上一个**旧**提交点。
        self._forget_read_caches()
        # 四份可增量维护的缓存紧接着按本笔的增量装回去（`list.append` / `dict[k]=v`）。上面那一句
        # 同时就是**退化路径**：回滚、外部变更、提交号不连号或判不了时，这里什么都不做，下一次读
        # 从盘上整份重建（`_read_caches_can_patch()` 逐条判）。
        self._restore_read_caches_after_commit(previous, kept, added_vectors, added_nodes)
        self._sync_providers()
        # **接线点③的还锁**：提交点换完 = 事务窗口结束、深度回开库基线。必须放在最后一句：`_write_commit()` 抛异常时这里
        # 还没执行，那一笔由调用方的 `_rollback()` 还——两处各还一次，谁都不会多还。
        self._release_txn_lock()

    def _write_commit(self, committed: "_Committed") -> None:
        """把提交点写成 `commit.json`（先 `.tmp` 再 `os.replace`，同盘 rename 是原子的）。"""
        self.path.mkdir(parents=True, exist_ok=True)
        temporary = self.path / COMMIT_TMP
        text = json.dumps(committed.to_payload(), ensure_ascii=False, indent=1) + "\n"
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path / COMMIT_MANIFEST)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    def _load_commit(self) -> "_Committed":
        """读提交点。**没有提交点的库分两种**，分界是「空目录 vs 有库痕迹」：

        * **空目录**（一个库痕迹都没有）⇒ 照旧：`lengths` = 全部 tracked 文件的实际大小（全是 0）。这一支**不能删**：`__init__` 无条件走到这里，而 `create()` 是实例方法 ⇒ 无条件拒绝会让**没有任何人能建出第一个库**；
        * **有库痕迹、却没有提交点** ⇒ `UnsupportedFormat` + 重建命令。

        ## 这里**不**能诊断「它是 v0」

        判据只有「有痕迹、没有提交点」这一条，它**不是**版本指纹：校验读不出盘上那些字节是哪一版写的。反例就在写路径上——`create()` 先写 `schema.json` 再 `_write_commit()`，崩在两步之间就是「有 schema、无提交、一条向量都没有」的**半成品**。所以报错只能说「**没有提交点 ⇒ 无法判断它是什么版本**」，然后把两条出路都列出来：半成品 ⇒ 删掉重建；真 v0 ⇒ 用原始数据重建。

        为什么不再「一律认账」：真 v0 的向量身份行没有 `born_seq`，而「缺的键当 0」会让 `AS OF 0 == 默认读` **恒真**——那是一条永远不会红的判据。拒绝静默打开不是「永久拒绝」，是「**不许猜**」。
        """
        path = self.path / COMMIT_MANIFEST
        if not path.is_file():
            # "库痕迹"= 元信息或任何一个追加式投影文件（与 `_tracked_names()` 同一份口径）。
            meta = self.path / "schema.json"
            traces = ([meta.name] if meta.is_file() else []) + self._tracked_names()
            if traces:
                raise UnsupportedFormat(
                    f"这个库的格式版本不认识：{self.path} 里有库文件"
                    f"（{', '.join(traces)}）却没有提交点 {COMMIT_MANIFEST}——"
                    f"**没有提交点 ⇒ 无法判断它是什么版本**（提交点是唯一记着"
                    f"「哪些字节算数」的东西，没有它，盘上那些字节是哪一版写的、"
                    f"写完没有，校验都读不出来）。两条出路："
                    f"① 它是 `create()` 崩在两步之间留下的**半成品**（先写 schema.json、"
                    f"再落提交点）⇒ **删掉那个目录重建**；"
                    f"② 它是迁移基线之前的**真 v0** 库（向量身份行没有 `born_seq`）⇒ "
                    f"用原始数据重建。" + _rebuild_hint())
            lengths = {}
            for name in self._tracked_names():
                lengths[name] = (self.path / name).stat().st_size
            return _Committed(lengths=lengths)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"提交点读不懂（不是合法 JSON）：{path}：{exc}") from exc
        return _Committed.from_payload(payload, where=str(path))

    # ------------------------------------------------------------ 版本账（spec-1 §6.2）

    def _load_versions(self) -> None:
        """载入两份版本账（开库时一次；之后只在 `_forget_read_caches()` 里失效重读）。

        两份文件都在 `_tracked_names()` 里 ⇒ `_recover` 已按提交点截过；这里再按 `lengths` 切一次（与 `_committed_lines` **同一口径**），所以**本笔已写、还没提交的版本行**不会从读侧看得见。加载规则见 `_read_version_log` / `_read_version_index`（残尾 / 未知码 / 段数不对 ⇒ `Corrupt`）。

        ⚠️ 这里只做**读 + 解包 + 校验**：`versions.log` 读成列式（`_version_log`，不构造 `VersionRecord`），
        `versions-by-key.tsv` 校验完只留下扁平行（`_VersionIndex`，不建 dict）。两处物化都推迟到第一次
        真正按条 / 按 key 读的时候——但「坏文件开库就报」不变：所有 `Corrupt` 都在本方法里抛。
        """
        self._version_log = _read_version_log(
            self.path / VERSIONS_LOG,
            # ⚠️ **默认值必须是 0，不是 `None`**：`None` 在 `_read_version_log` 里的语义是「读整份文件」（离线重建用）。提交点里
            # **还没有**这个键的库若传 `None`，事务在飞时读侧就会读出**未提交**的版本行——而同一时刻 `version_index_size()` 是 0，
            # 两个读数互相矛盾。
            committed_size=self._committed.lengths.get(VERSIONS_LOG, 0))
        # 列式结果换了，旧的那份物化元组必须作废（否则会拿上一份列式数据拼出来的记录当新账）。
        self._versions = None
        self._versions_by_key = _read_version_index(self._committed_version_index_lines())

    def _committed_version_index_lines(self) -> list[str]:
        """`versions-by-key.tsv` **已提交**的那几行。

        复用 `_committed_lines`（「按提交点切字节 + 解 UTF-8 + splitlines」的唯一一份实现），只补它不表达的那一件事：**提交段是不是以换行收尾**（`splitlines()` 会把半行也当成一行）。`_recover` 已经把「提交长度落在行中间」判成 `Corrupt`，所以这里能见到的半行只可能来自「盘上比提交点短」那一格——那时**丢掉末行、不报错**（丢的是一行派生索引，可由 `versions.log` 重建）。
        """
        path = self.path / VERSIONS_BY_KEY
        if not path.is_file():
            return []
        try:
            lines = self._committed_lines(path)
        except UnicodeDecodeError as exc:
            raise Corrupt(
                f"CORRUPT：{path.name} 的已提交那一段不是 UTF-8 文本（{exc}）——"
                f"它是**派生索引**：用 `MultiModelStore.rebuild_version_index(库目录)` 从 "
                f"{VERSIONS_LOG} + 行段重建（或从备份还原），别去修它的字节") from exc
        if not lines:
            return []
        boundary_at = min(self._committed.lengths.get(VERSIONS_BY_KEY, 0),
                          path.stat().st_size)
        if boundary_at <= 0:
            return []
        with open(path, "rb") as handle:
            handle.seek(boundary_at - 1)
            complete = handle.read(1) == b"\n"
        return lines if complete else lines[:-1]

    def version_records(self) -> tuple[VersionRecord, ...]:
        """已提交的全部版本区间，**按文件顺序**；`kind` 是**名字**，不是 u8 码。

        返回类型写死：要拿它做 `start_row` → `seq` 的区间反查。读数**跟着提交点走**：`_forget_read_caches()` 把这份缓存置空，下一次读再按提交点切，所以「同一进程里刚提交的版本」看得见、「已回滚那一笔」看不见。

        **物化时机**：开库只读列式（`_version_log`），本方法是整份元组**唯一**的物化点，第一次调用建一次、
        之后返回**同一份缓存对象**。不能每次调用重建：`row_born_seq()` 是按行调用它的，21 万行 × 每次重建
        就是 O(N²)。
        """
        if self._versions is None:
            if self._version_log is None:
                self._load_versions()
            log = self._version_log
            self._versions = () if log is None else log.records()
        return self._versions

    def version_index_size(self) -> int:
        """`versions-by-key.tsv` 索引里的**条目数**：`(kind, key)` 有几组。

        ⚠️ **不是字节数、也不是区间数**：同一个 key 有两个区间时这里仍然是 **1**。名字很容易被读成「这个文件多少字节」，所以这句话写死在 docstring 里。读数与 `version_records()` 同一套失效纪律。
        """
        if self._versions_by_key is None:
            self._load_versions()
        return len(self._versions_by_key or {})

    # ------------------------------------------------------ 行级时态（spec-1 §4.1）

    def row_born_seq(self, kind, row_id: int) -> int:
        """第 `row_id` 行**生下来的那一笔提交**的 `seq`（`versions.log` 的区间反查）。

        ## 三道完整性检查（缺一条都会让「这一行生在哪一版」变成编出来的答案）

        1. **一条区间都没覆盖** ⇒ `Corrupt`（返回 0 / `None` 都是编造）；
        2. **被多条区间同时覆盖** ⇒ `Corrupt`——「一个行号只该被一条区间覆盖」这条契约唯一能被执行的地方就是这里；**首命中即 `return`** 会让损坏静默通过；
        3. 恰好覆盖一条 ⇒ 返回它的 `seq`。

        判据是 `start_row <= row_id < start_row + n_rows`（**区间判断**，不是拿 `start_row` 当行号）：宽度 1 的区间上两者同值，宽度 ≥ 2 时只有前者对。

        `kind` 走 `_coerce_kind`：`version_records()` 的 `kind` 是名字（`str`），拿 `_Kind` 来查要先归一，否则一条都命中不了。

        `row_id` 的形态在这里**也**校验：`None` / `bool` / 负数 / 非 int 当场 `ValueError`。不校验的两种误判：`True` 会被当成第 1 行；负数会落到「没有任何区间覆盖 ⇒ `Corrupt`」（把「不是行号」报成「版本账坏了」）。
        """
        name = _coerce_kind(kind).value
        row_id = _check_count(row_id, where="row_born_seq 的 row_id")
        hits = [record for record in self.version_records()
                if record.kind == name
                and record.start_row <= row_id < record.start_row + record.n_rows]
        if not hits:
            raise Corrupt(
                f"CORRUPT：{name} 的第 {row_id} 行没有任何版本记录覆盖"
                f"（{VERSIONS_LOG} 与行段不一致）——返回 0 或 None 都是编造出生序号")
        if len(hits) > 1:
            raise Corrupt(
                f"CORRUPT：{name} 的第 {row_id} 行被 {len(hits)} 条区间同时覆盖："
                f"{[(record.seq, record.start_row, record.n_rows) for record in hits]}"
                f"（{VERSIONS_LOG} 坏了）——一个行号只该被一条区间覆盖，"
                f"取第一条会让损坏静默通过")
        return hits[0].seq

    def row_dead_seq(self, kind, row_id: int) -> int | None:
        """第 `row_id` 行**死在那一笔提交**的 `seq`（`<段名>.rows.del` 的 `death_seq`）；**活行**、或这个 kind 还没有行段 ⇒ `None`。

        ## 三级取数（顺序既是代价，也是权威顺序）

        1. **已打开的段对象**（`self._rows`）⇒ 直接问 `RowSegment.death_seq_of()`；
        2. 段没开着、但 `<kind>.rows` **在盘上** ⇒ `RowSegment(path, create=False)` 读一次（读的是**盘上那一份**墓碑，读完就关）。**`create=False` 必须在场**：`create=True` 会 **unlink 同名 `.del`** ⇒ 用它读一个「段文件不在、墓碑还在」的库，读一下就把墓碑删了；
        3. 段文件**不在** ⇒ `None`：没有行段就没有「死的行」。

        **`None` 与 `0` 分得开**：`0` 是合法的 `seq`（迁移基线），活行不许返回 `0`。

        ## 第 1 级与第 2 级**在正常路径上**给出同一个答案（不是无条件等价）

        内存里的每一条墓碑在写入时就 flush 进了 `.del`，所以「**总是现开段读盘**」（删掉第 1 级）在正常路径上是**等价变异**：盘上读回同一个 `death_seq`。保留第 1 级只是不重复扫段。

        ⚠️ **例外只有一格**：会话**中途**被外部把 `.del` 截短之后，两级会不同——第 1 级仍返回内存里的旧值，第 2 级读到截短后的文件（那条墓碑没了 ⇒ `None`）。这不是「等价」，而是两级各自的权威范围：内存是「本进程见到的墓碑」，盘是「打开那一刻的墓碑」。会话中途的外部截短**没有判据**（如实登记）。

        ## 行号越界时的四种结局（**保留现状**，不改语义）

        * `row_born_seq(kind, row_id)`：一条区间都没覆盖 ⇒ `Corrupt`；
        * **本函数、段文件在**但 `row_id` 越界 ⇒ `IndexError`（与 `RowSegment.death_seq_of()` 共用同一套行号校验）；
        * **本函数、段文件在、但段比提交点短** ⇒ `Corrupt`：提交过的行不见了，不是「行号越界」（门在 `_check_row_segment_shape()`）；
        * **本函数、段文件不在** ⇒ `None`——**任何 `row_id` 都返回 `None`**，与「活行」**不可分**（「没有段 ⇒ 不知道」是诚实的）。
        """
        name = _coerce_kind(kind).value
        row_id = _check_count(row_id, where="row_dead_seq 的 row_id")
        segment = self._rows.get(name)
        if segment is not None:
            return self._row_death_of_segment(
                name, segment, row_id, where=f"row_dead_seq 的 {name}")
        path = self.path / f"{name}{ROW_SUFFIX}"
        if not path.is_file():
            return None
        segment = RowSegment(path, create=False)
        try:
            return self._row_death_of_segment(
                name, segment, row_id, where=f"row_dead_seq 的 {name}")
        finally:
            segment.close()

    def read_at(self, seq):
        """`AS OF seq` 的**只读视图**（**只做引擎层**；语法与 CLI 归查询层）。

        ## 语义（spec-1 §6.1）

        1. **缺省（`AS OF` 不带号）= `head` 归查询层**；**引擎层要求显式 `seq`**，本口不给默认值：调用方要「现在这一版」就显式传 `store.head`——引擎层自己再定义一个「默认时刻」就是第二个口径；
        2. `s > head` ⇒ **报错**（不是返回空集：空集会把「这个时刻还没发生」伪装成「那一版什么都没有」）；
        3. `s < 0` ⇒ 报错；`bool` / 非整数也报错（`True` 会被当成第 1 版）；
        4. `s = 0` ⇒ 回填快照：谓词天然滤掉 `born_seq > 0` 的行 ⇒ **新库是空的**。⚠️ `AS OF 0 == 默认读` 的**完整**判据要等「有回填行的库」（迁移）⇒ 本 Task **BLOCKED**，不为了让它绿去给 `s = 0` 写特例；
        5. 行与向量**用同一个可见性谓词**（`_visible_at`，全仓只有那里一处比较逻辑）。

        返回的视图**不需要调用方关闭**：它用的只读段句柄与 born 表都是 store 级缓存（每个 kind 只开/算一次），由 `store.close()` 关、由 `_forget_read_caches()` 整份丢掉。视图**不缓存数据本身**——每次取数现读提交点那一段，缓存只是「怎么找」，所以视图活着的时候库又提交了一笔，取数仍按**当时**的提交点回答。

        ⚠️ **`store.close()` 之后视图不可再用**：取数会抛 `ValueError`。要接着读请重新打开库。

        视图的四个口是 `get_row` / `get_vector` / `all_keys` / `all_rows`。**`all_keys` 与 `all_rows` 只活在这个视图上**——不往 `MultiModelStore` 上新增同名公开口（store 上只有 `all_rows(kind)`，它是「按版本整表读」这个操作本身，**不是** `get_row` 的循环包装：逐行 `get_row` 是反向线性扫，全表 O(N²)）。
        """
        value = _check_count(seq, where="read_at 的 seq")
        if value > self.head:
            raise ValueError(
                f"read_at 的 seq {value} 越过了提交点 head={self.head}——`AS OF` 只回答"
                f"**已经提交过**的时刻；越界返回空会把它伪装成『那一版什么都没有』")
        return _ReadAtView(self, value)

    def _row_segment_for_reading(self, kind: str, cache: dict) -> RowSegment | None:
        """读侧按 `kind` **复用**段句柄（**`create=False`**，绝不 unlink `.del`）；没有段文件 ⇒ `None`。

        为什么要有这个私有入口：`temporality_gaps()` 要逐行读 `death_seq`，而**逐行调 `row_dead_seq()`** 会让它的第二级**每行重开一次 `RowSegment`**（每次打开都 `_scan()` 整段）⇒ 审 N 行退化成 O(N²)。`cache` 由调用方持有：**每个 kind 只开一次**，并且只放**这个函数自己打开的**句柄——`self._rows` 里已有的段是借来的，不归它关。
        """
        if kind in cache:
            return cache[kind]
        segment = self._rows.get(kind)
        if segment is not None:
            return segment                   # 借用：调用方不许关（它不是 cache 里的）
        path = self.path / f"{kind}{ROW_SUFFIX}"
        if not path.is_file():
            return None
        segment = RowSegment(path, create=False)
        cache[kind] = segment
        return segment

    def _row_segment_for_as_of(self, kind: str) -> RowSegment | None:
        """`read_at` 视图用的只读段句柄：**每个 kind 只开一次**、**`create=False`**。

        与 `_row_segment_for_reading()` 的差别只有**生命周期**：那个的句柄归调用方，这个归 store——视图可能活很多次调用，而每次 `get_row` 重开段 + `_scan()` 会把 AS OF 查询变成 O(N) 重复扫。**`store.close()` 之后视图不可再用**（这里抛 `ValueError`）：句柄归 store，关库之后新开的句柄再没人关（Windows 上会挡住目录删除）。
        """
        if self._closed:
            raise ValueError(
                "库已关闭：`AS OF` 视图用的段句柄归 store，`close()` 之后不能再取数"
                "（重新打开库再建视图）")
        if kind in self._as_of_rows:
            return self._as_of_rows[kind]
        path = self.path / f"{kind}{ROW_SUFFIX}"
        if not path.is_file():
            self._as_of_rows[kind] = None
            return None
        segment = RowSegment(path, create=False)
        self._as_of_rows[kind] = segment
        return segment

    def _born_seq_table_for_as_of(self, kind: str) -> dict[int, int]:
        """`kind` 的 `行号 → born_seq` 表（**每 kind 只展开一次**，与段句柄同生命周期）。

        为什么必须有这张表：`get_row()` 要对**每一行**判可见性，而 `row_born_seq()` 每次是 O(版本记录数) ⇒ 逐行调它会让一次 `AS OF` 点查变成 O(N × R)（5 万行的真库等于 2.5e9 次比较）。展开本身是 O(行数 + 区间数)，且 `_expand_version_intervals()` 已经把**上界校验 + 查重**一次做齐。失效点与 `_as_of_rows` **同一个**：两份缓存描述的是同一个提交点，分开清就会「行数用新的、born 表用旧的」。
        """
        if kind in self._as_of_born:
            return self._as_of_born[kind]
        intervals = [(record.seq, record.start_row, record.n_rows)
                     for record in self.version_records() if record.kind == kind]
        born = _expand_version_intervals(
            intervals, kind=kind,
            limit=self._committed.committed_rows.get(kind, 0),
            where=kind, source=VERSIONS_LOG)
        self._as_of_born[kind] = born
        return born

    def temporality_gaps(self) -> tuple[str, ...]:
        """charter H3 的翻案判据：**向量与行的 `(born, dead)` 逐条一致**。

        返回**差异描述元组**（空元组 = 一致）。每条差异以 `born: ` 或 `dead: ` 开头，一眼看得出是哪一半不一致。**不返回布尔**：布尔说得清「有没有」，说不清「哪里」。

        ## 对齐口径是「按版本的序数」，不是三元组

        `versions.log` 没有 `src_id`、`vectors.ids` 没有行号 ⇒ 唯一不自欺的对齐是：对每个 `(kind, _sort_key(src_id))`，把版本区间按 `seq` 排序、把区间内的行**按行号展开**，再与 `vectors.ids` 里该 key 的记录**按行序**逐条配（第 k 条对第 k 条）。**对齐键里没有 born / dead**——用 born 去找 born 所在的区间，那条断言恒真。展开是必须的：同一 key 在同一笔里写两次会合成**一条 `n_rows = 2` 的区间**，「一条区间算一版」会在这种夹具上凭空报「条数不等」。

        ## 只比较**两侧都存在**的 key（交集）

        **有版本行但完全没有向量记录不算时间性差异**——那是 `verify()` 裁定① 的领域（没有文本的实体不欠向量投影：`put_row` 写的行、没有向量投影的 `user`）。本函数只回答「同一个实体在行侧与向量侧的时间坐标是否一致」；只有一侧存在的 key 无从比较，把它报成差异会把 `verify()` 的领域在这里重报一遍，还会误伤合法库。

        ## 两个投影各用各的读数（**不许同源**）

        行侧 `born` 来自**版本账的区间展开**（`versions-by-key.tsv`；与 `row_born_seq()` **同一套区间契约、不同文件**——那个读 `versions.log`），`dead` 来自段文件的 `death_seq_of()`；向量侧 `born` 来自 `vectors.ids`，`dead` 来自 `vector_dead_records()`。**行侧的 `dead` 不许改用 `vector_dead_records()`**——那会变成「向量死表跟自己比」，恒真。

        ## 出生序号在**展开区间时一次算完**

        逐行调 `row_born_seq()` 是 O(行数 × 区间数)：它没有 `src_id` 参数，只能扫该 kind 的全部区间（5 万行 × 5 万区间 = 2.5e9 次比较）。展开时手上就有每个 `(seq, start_row, n_rows)` ⇒ 顺手建 `行号 → seq` 表。

        **完整性检查一条都不许丢**：②（**被两条区间同时覆盖**）在展开建表时查；上界（`start_row + n_rows` 不得越过该 kind 的已提交行数）也在展开**之前**查——两条都在 `_expand_version_intervals()` 里（同一份实现，否则上界那一格会漂）。①（一条区间都没覆盖）在这条路径上**结构上不可达**（`row_ids` 就是那张表的键），它由公开入口 `row_born_seq()` 守着。

        ⚠️ **这份查重只覆盖交集里的 key**（已知边界，不是缺陷）：`put_row` 写出的、没有向量记录的 key 不进交集、从不展开 ⇒ 那份派生索引里即使有「同一行号被两条区间覆盖」，本函数也**看不见**。

        ## `vector_dead.log` 里同一行两条死记录 ⇒ `Corrupt`

        `dead_records` 的键是**向量行号**：同一条死行表里两行指同一个行号，说明它被写坏或改过。字典推导会让后者静默覆盖前者，所以建表时查重。

        ## 段句柄**每个 kind 只开一次**

        逐行调 `row_dead_seq()` 会每行重开段、每开一次扫一遍整段 ⇒ O(N²)。这里按 kind 复用，循环结束在 `finally` 里关掉自己开的那些（`create=False`——`_rows_of()` 会 unlink `.del`）。

        ## 已知边界（不改实现）

        本轮 `vectors.ids` 一行对一行。spec-5 的 `n`（一实体 k 个 chunk）会让一个 key 有 k 条向量记录对 1 行 ⇒ 到那时本判据要改成「**该版的那一行**的 `(born, dead)` 与**它的全部 chunk 记录**逐条相等」。
        """
        gaps: list[str] = []
        records = self._committed_vector_records()
        dead_records: dict[int, VectorDeadRecord] = {}
        for record in self.vector_dead_records():
            if record.row in dead_records:
                raise Corrupt(
                    f"CORRUPT：{VECTOR_DEAD} 里第 {record.row} 行向量有**两条**死记录"
                    f"（后一条会静默覆盖前一条）——同一行只该死一次，它说明死行表"
                    f"被写坏或改过；不许猜哪一条算数，要接着用只能从备份还原/整库重建")
            dead_records[record.row] = record
        vectors_by_key: dict[tuple[str, str], list[tuple[int, dict]]] = {}
        for row, item in enumerate(records):
            key = (item["kind"],
                   _sort_key(item["src_id"], where=f"{VECTOR_IDS} 第 {row + 1} 行的 src_id"))
            vectors_by_key.setdefault(key, []).append((row, item))
        index = self._versions_by_key
        if index is None:
            self._load_versions()
            index = self._versions_by_key or {}
        pinned: dict[str, RowSegment] = {}
        try:
            for key in sorted(set(index) & set(vectors_by_key)):
                kind, key_text = key
                where = f"{kind}/{key_text}"
                intervals = sorted(index[key])
                # **展开区间时把「行号 → 出生 seq」建成表**：逐行调 `row_born_seq()` 是 O(行数 × 区间数)（它没有 `src_id`
                # 参数），而这里手上有每个 `(seq, start_row, n_rows)`，一次展开就是 O(区间数 + 行数)。
                # **上界校验与查重都在 `_expand_version_intervals()` 里**（与 `read_at(...).all_keys()` 同一份实现）。
                born_by_row = _expand_version_intervals(
                    intervals, kind=kind,
                    limit=self._committed.committed_rows.get(kind, 0), where=where)
                row_ids = sorted(born_by_row)
                entries = vectors_by_key[key]
                if len(row_ids) != len(entries):
                    gaps.append(f"born: {where} 的版本账覆盖 {len(row_ids)} 行，"
                                f"而 {VECTOR_IDS} 有 {len(entries)} 条记录（条数不等）")
                # **段句柄每个 key 取一次，不是每行一次**：`_row_segment_for_reading()` 本来就是「per-kind 只开一次」的
                # 唯一入口，而把它写在逐行循环里会让一次 O(行) 的读数多付 O(行) 次函数调用 + 字典查找（大库 82,719 行）。
                # 取数口径一个字不变：还是那个 `(create=False)` 的段、还是 `death_seq_of()`。
                segment = self._row_segment_for_reading(kind, pinned)
                for row_id, (vector_row, item) in zip(row_ids, entries):
                    born_seq = born_by_row[row_id]
                    if born_seq != item["born_seq"]:
                        gaps.append(f"born: {where} 的第 {row_id} 行 born={born_seq}，而向量第 "
                                    f"{vector_row} 行 born_seq={item['born_seq']!r}")
                    dead_seq = None if segment is None else segment.death_seq_of(row_id)
                    record = dead_records.get(vector_row)
                    vector_dead_seq = None if record is None else record.dead_seq
                    if dead_seq != vector_dead_seq:
                        gaps.append(f"dead: {where} 的第 {row_id} 行 dead={dead_seq!r}，"
                                    f"而向量第 {vector_row} 行 dead_seq={vector_dead_seq!r}")
        finally:
            for segment in pinned.values():
                segment.close()
        return tuple(gaps)

    # ------------------------------------------------------ 入库时间（spec-1 §6.3 / D-23）

    def committed_at(self, seq) -> int | None:
        """`seq` 那一笔提交的**入库时间**（秒级 epoch，`commits.log` 里的 `i64`）；没有 ⇒ `None`。

        这是取「入库时间」的那一个读口（§7 的「观测」轴）：只给写入口是不够的，下游拿不到那个数。

        ## 三条口径

        1. **原样取自 `commits.log`**：不吃 `created_at`、不用墙钟现造。缺就报 `None`（「这一版是什么时候写进库的」没有第二次机会——`versions.log` 只有号、`commit.json` 只有 HEAD，两者都推不出时间）；
        2. **跟着提交点走**：只读 `lengths[COMMITS_LOG]` 那一段。所以事务在飞时**看不见**本笔那 16 B——那是「未提交的时间戳」，与「未提交的行」同一条纪律；
        3. `seq` **不猜**：`bool` / 负数 / 非 int 当场报错；不认识的号返回 `None`，不返回 0 也不返回最接近的那一条。
        """
        wanted = _check_count(seq, where="committed_at 的 seq")
        if self._commits is None:
            self._load_commits()
        return self._commits.get(wanted)

    def _load_commits(self) -> None:
        """载入 `commits.log` 的**已提交那一段**（开库时一次；之后只在失效点重读）。

        `committed_size` **显式给 `lengths` 里的值、缺键给 `0`**：`None` 的语义是「读整份文件」，而这份文件**不可重建**、也没有离线读者 ⇒ 那个默认值在这里只会让事务在飞时把本笔那 16 B 读进「已提交」读数。加载规则（残尾 / 与 `head` 对不上 ⇒ `Corrupt`）全在 `_read_commit_log` 里。

        ## 存成 `dict`（不是元组）

        唯一的使用者按号查（调用次数与结果行数同阶）：存成元组 ⇒ 每次线性扫 ⇒ 下游退化成 O(N²)。`_read_commit_log` 仍然返回有序元组——它要**校验** `seq` 严格递增，那是顺序敏感的事。
        """
        records = _read_commit_log(
            self.path / COMMITS_LOG,
            committed_size=self._committed.lengths.get(COMMITS_LOG, 0),
            head=self._committed.head)
        self._commits = {seq: at for seq, at in records}

    # ------------------------------------------------------ HISTORY OF（spec-1 §6.2）

    def history_of(self, key, *, segments: dict | None = None) -> tuple[VersionView, ...]:
        """`HISTORY OF <key>` 的**版本序列**（按 `seq` 升序，一版一条）。

        ## 取数口径

        * 区间来自 **`versions-by-key.tsv`**：键列是 `_sort_key(src_id)`，**正算去查**，不反推；
        * 展开走 `_expand_version_intervals()` —— 上界与查重只有那一份实现；
        * 每一版的字节走 **`_row_bytes_of_segment()`**（与公开的 `read_raw()` **同一处**：返回 payload、**不含 4 B 前缀**）⇒ `digest = sha256(payload)`、`n_bytes = len(payload)`；
        * 墓碑状态走 **`_row_death_of_segment()`**、入库时间走 **`committed_at()`**；`created_at` / `updated_at` 从 payload 取，缺 ⇒ `None`；
        * 索引与入库时间都**跟着提交点走**，事务在飞时看不见本笔的版本行与时间戳。

        ## 段句柄**一次**开完（不是每版一次）

        逐版调 `read_raw()` + `row_dead_seq()` 会在「库刚打开、`self._rows` 里还没有这个段」时**每版重开一次 `RowSegment`（每次都 `_scan()` 整段）**：纯 `history_of` 就是 **2N 次**。这里按 kind **借/开一次**，循环结束在 `finally` 里关掉**自己开的**那个。取数语义与两个公开读口逐字相同：**都落到 `_row_bytes_of_segment()` / `_row_death_of_segment()` 那一处**（形状门也在那里，将来加门三个口一起继承）。

        ## 行段比提交点短 ⇒ `Corrupt`（不是 `IndexError`）

        提交点里 `committed_rows[kind]` 说这个 kind 有 N 行，盘上却不够 N 行（极端：被截成 0 字节）⇒ `_check_row_segment_shape()` 在读第一行之前就报 `Corrupt`。不这么判的话 `RowSegment.read_raw()` 抛 `IndexError`，用户看到 Traceback，而消息把「库坏了」说成「行号越界」。

        ## `n_rows > 1` 的区间**必须展开成 N 版**

        同一个 key 在同一笔里写两次 ⇒ TSV 里是**一行 `n_rows=2`**，而 `HISTORY` 要吐**2 条**（`seq` 相同、`digest` 不同）。「一条区间算一版」会静默丢掉一版。同 `seq` 内按**行号升序**（写序），排序键是 `(seq, row_id)`——按 `start_row` 排的实现会在「行号序与 seq 序相反」的库上给出另一个顺序。

        ## `AS OF` 的缺省**不在这里**，`s = 0` 也没有特例

        引擎层只回答「已提交的全部版本」；「缺省 = `head`」是**查询层**的口径。`read_at(seq)` 同样要求显式 `seq`，两个口都不给自己定一个「默认时刻」（那样 `head` 就有了第二个来源）。

        ## 已知边界：派生索引坏了由 `rebuild_version_index()` 负责，读口**不诊断**

        `versions-by-key.tsv` 是**派生索引**：`versions.log` + 行段才是事实来源。一份**可解析但错序/错 key** 的 TSV 会让 `HISTORY` 与 `AS OF` 对同一个实体给出不同的 `seq`，而本读口**不报错**——它只回答「按这份索引看，这个 key 的版本序列是什么」。发现分叉请跑 `MultiModelStore.rebuild_version_index(库目录)`。

        `key` 必须是 `EntityKey`；没有行形态的 kind（`follow`）当场 `ValueError`。一个**从没写过**的 key 返回**空元组**（不是 `Corrupt`：查无此实体与「版本账坏了」是两件事）。
        ## `segments=`：**批量调用必须传**

        不传的时候每次调用自己开一个段、用完关掉（见下面的 `pinned`）；传进来就复用，而且
        **由调用方负责关**。这条不是为了省事：段句柄一开就要 `_scan()` 整份行段，
        **逐键调用 = 逐键全表扫**。实测（`zone500bge`，13,910 个成员）：
        `mm-workspace --update --dry-run` 要 69–81 s，其中 `_scan()` 占 **210 s / 230 s**
        （cProfile：`_read_at` 被调用 **1.06 亿次**）。传一个共享 dict 之后，同一个 kind 只扫一次。
        """
        if key is None:
            raise ValueError("history_of 的 key 不能是 None（没有身份就没有版本序列）")
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"history_of 的 key 必须是 EntityKey（身份由 `identity` 归一），收到 "
                f"{type(key).__name__}：{key!r}")
        name = key.kind
        # 没有行形态的 kind 在这里当场报错（`_columns_of` 的措辞比 `_sort_key` 更贴题）
        self._columns_of(name)
        sort_key = _sort_key(key.src_id, where=f"HISTORY 的 {name}.src_id")
        if self._versions_by_key is None:
            self._load_versions()
        intervals = (self._versions_by_key or {}).get((name, sort_key), ())
        if not intervals:
            return ()
        limit = self._committed.committed_rows.get(name, 0)
        born = _expand_version_intervals(
            intervals, kind=name, limit=limit, where=f"{name}/{sort_key}")
        # 排序键 **(seq, row_id)**：seq 才是版本序；同 seq（宽区间）内按行号（写序）。
        ordered = sorted(born.items(), key=lambda item: (item[1], item[0]))
        # **共享缓存**：`segments` 传进来就是借的（批量调用方持有、由它关），不传就自己开自己关。
        pinned: dict[str, RowSegment] = segments if segments is not None else {}
        owns_segments = segments is None
        try:
            segment = self._row_segment_for_reading(name, pinned)
            if segment is None:
                raise Corrupt(
                    f"CORRUPT：HISTORY 说 {name}/{sort_key} 有版本区间，而行段 "
                    f"{name}{ROW_SUFFIX} 不存在——两份账对不上，读不出任何一版的字节")
            out: list[VersionView] = []
            for row_id, seq in ordered:
                raw = self._row_bytes_of_segment(
                    name, segment, row_id,
                    where=f"HISTORY 的 {name}/{sort_key}")
                payload = _row_payload_from_blob(
                    raw, path_name=f"{name}{ROW_SUFFIX}", row_id=row_id)
                out.append(VersionView(
                    seq=seq,
                    kind=name,
                    src_id=key.src_id,
                    digest=hashlib.sha256(raw).hexdigest(),
                    n_bytes=len(raw),
                    dead_seq=self._row_death_of_segment(
                        name, segment, row_id,
                        where=f"HISTORY 的 {name}/{sort_key}"),
                    created_at=payload.get("created_at"),
                    updated_at=payload.get("updated_at"),
                    committed_at=self.committed_at(seq)))
        finally:
            if owns_segments:            # 借来的缓存不归这里关（调用方还要继续用）
                for opened in pinned.values():
                    opened.close()
        return tuple(out)

    def mark_rebuilt(self) -> None:
        """把 `source_commit_seq` 置成当前 `head`（一次全库重建**做完了**）。

        ## 重建**不是**一次提交

        它不产生新数据、不分配新 `seq`。若走 `_commit_atomically()`，`next_seq` / `head` 会各推进一格 ⇒ 出现一个**从来没有数据的 `seq`**，而 `source_commit_seq` 会记成「重建之前」那一版（要的是**重建完成时**的 `head`）⇒ 「这个库由哪一版重建而来」从此差一格。所以这里只换这一格、只重写提交点：`_write_commit()` 不碰 `lengths`，也不碰那两个读数。

        ⚠️ **这不是一条「开库期会红」的判据**：一个把重建实现成提交的实现，`commits.log` 的行数与 `head` 会**一起**前进 ⇒ `max(seq) == head` 仍然成立。抓它的是**代码审查 + 用例**。

        **先构造、再赋值**（`replace`）：`_write_commit()` 抛异常时内存里那份不能已经「看起来重建过了」——否则下一次 `_commit_atomically()` 会把一个**没写进盘**的 `source_commit_seq` 带进新的提交点。
        """
        self._refuse_write("改提交点（`mark_rebuilt`）")
        committed = replace(self._committed, source_commit_seq=self._committed.head)
        self._write_commit(committed)            # 只换提交点，不推进两个读数
        self._committed = committed
        self._forget_read_caches()

    @staticmethod
    def rebuild_version_index(root) -> bytes:
        """只用 `versions.log` + 行段重算整份 `versions-by-key.tsv`，**返回字节、不落盘**。

        这是这份文本索引敢存在的唯一理由：它随时可以由事实来源重算出来，所以它可以丢、可以截、可以当成一次性的。

        ## 口径钉死：按 `seq` 回放 run，**不做全局排序**

        run 内按 `(kind, _sort_key(src_id), start_row)` 排序，run 间按写入序（文件顺序 = `seq` 升序）。做全局排序的话，在「提交序与 key 序不一致」的库上重建与增量写出会给出**不同字节**，`rebuilt == first` 就成了一条恒红的判据。`start_row` 是排序键的第三段：同一个 key 在一笔里有两个区间时，只按前两列排，顺序就靠「注册顺序恰好也是行号顺序」这个巧合撑着。

        **不许读现存的 TSV**（那是「抄一遍」）；`src_id` 走 `_row_payload_ignoring_tombstones()`——墓碑行的载荷照样是它当初的身份，用 `_row_at()` / `RowSegment.read()` 会拿到 `{}` / `None`。`src_id` → 键列走 `_version_index_key()`（与增量写同一份校验），行格式走 `_version_index_line()`：两边一旦各写一遍，`rebuilt == first` 会在字段顺序上分叉。
        """
        root = Path(root)
        # 离线重建要按条回放 run ⇒ 这里显式物化（这是 `_read_version_log` 唯一的物化调用方）。
        records = _read_version_log(root / VERSIONS_LOG).records()
        lines: list[str] = []
        index = 0
        while index < len(records):
            seq = records[index].seq
            run: list[tuple[str, str, int, VersionRecord]] = []
            while index < len(records) and records[index].seq == seq:
                record = records[index]
                payload = _row_payload_ignoring_tombstones(root, record.kind, record.start_row)
                src_id = payload.get(PK_COLUMN)
                if src_id is None:
                    raise Corrupt(
                        f"CORRUPT：{VERSIONS_LOG} 里 {record.kind} 的区间起点 "
                        f"{record.start_row} 那一行没有 {PK_COLUMN}——行段里每一行都带着"
                        f"身份，缺它就不是这个格式的行")
                run.append((record.kind,
                            _version_index_key(record.kind, src_id),
                            record.start_row, record))
                index += 1
            run.sort(key=lambda item: (item[0], item[1], item[2]))
            for kind, key, _start, record in run:
                lines.append(_version_index_line(kind, key, record.start_row,
                                                 record.n_rows, record.seq))
        return "".join(lines).encode("utf-8")

    # **写侧两个 helper 刻意和读侧放在一起**（而不是紧挨着 `_append_bytes` / `_note`）：`mutation_line5_task17_batch.py` 的
    # M07 锚的是「`_append_bytes` 末尾的 `_note(name)` 之后**紧跟** `_forget_read_caches`」，在中间插方法会把锚点打断。

    def _register_version(self, key: EntityKey, row_id: int, key_text: str | None = None,
                          *, seq: int | None = None) -> None:
        """记下「第 `row_id` 行属于哪一版」（**内存登记**；落盘在 `_before_commit()`）。

        ## 合并规则：四条**同时**成立才合并

        **同 kind、同 key、同 seq、行号正好接上**。跨 `seq` / 跨 `_begin()` **绝不合并**；而「同 key」这一条不能省——`versions-by-key.tsv` 是一行一个区间、**只带一个 `src_id`**，允许跨 key 合并会让另一个 key 凭空少一版，被写进去的那个白白多一版宽区间，而且**没有任何判据抓得到**。只查「登记表里紧邻的那一条」就够了：行号每次 +1 ⇒ 「接上」就意味着上一条正是前一行。

        `key_text` 由调用方在**追加行之前**用 `_version_index_key()` 算好（含控制字符校验）：本函数在追加之后才被调用，而「追加之后抛异常」留下的是一条**没记进 `_pending` 的孤儿行**（`_rollback` 只截记账过的文件）。

        ## `seq` 为什么可以显式给（迁移基线）

        spec-1 §6.2 要求**迁移必须写 `seq = 0` 的版本行**（每个有行段的 kind 一行、覆盖全部回填行），否则 `committed_rows[kind] == Σ n_rows` 在迁移库上恒红。这里只把**写入口**留出来：`seq=None` ⇒ 用本笔的 `_pending_seq`；`seq=0` ⇒ 迁移基线。**显式 `seq` 不要求事务在飞**，但写盘仍必须走 `_before_commit()` → `_commit_atomically()`（否则登记表会被 `_rollback` 清掉，或者根本不落盘）。

        ⚠️ **同一笔里不许混两个 `seq`**（基线也是）：`_write_versions()` 会在写任何字节之前当场拒——写侧整笔一个 run、重建按「相邻同 seq」切 run，混了会让 `rebuilt != first` 且不报错。基线请单独提交一笔。
        """
        if seq is None:
            seq = self._pending_seq
        if seq is None:
            raise RuntimeError(
                "没有正在飞的写事务却要登记版本行——版本行必须与它盖住的那一行在**同一个"
                "提交**里（`_begin()` 先于任何写盘）；迁移基线请显式传 `seq=0`")
        if seq < 0:
            raise ValueError(
                f"版本行的 seq 不能是负数：收到 {seq!r}（`seq = 0` 只留给迁移基线，"
                f"其余号的分配在 `_begin()`）")
        if key_text is None:
            key_text = _version_index_key(key.kind, key.src_id)
        entries = self._pending_versions
        if entries:
            last = entries[-1]
            if (last.kind == key.kind and last.seq == seq
                    and last.src_id == key.src_id
                    and last.start_row + last.n_rows == row_id):
                entries[-1] = last._replace(n_rows=last.n_rows + 1)
                return
        entries.append(_PendingVersion(key.kind, seq, row_id, 1, key.src_id, key_text))

    def _write_versions(self) -> None:
        """把本笔登记的版本区间落进两份版本账（**提交之前**，`_fsync_pending()` 之前）。

        ## 三件事一起做（缺一条都静默）

        1. `versions.log`：一条区间 **17 B** `<BQII>`、无头、只追加；写完 `_note()`（`_append_bytes` 做），`_recover` 才截得到它；
        2. `versions-by-key.tsv`：与它**同一批**写，一行一个区间；本笔若干行**先按 `(kind, _sort_key(src_id), start_row)` 排序**再写（追加式有序 run，**不保证整文件有序**）；
        3. **本笔无登记 ⇒ 一个字节都不写、也不创建文件**（`put_edge` / 纯删的批都会走到这里）。无条件写 `b''` 会造出 0 字节文件并 `_note` 进 `lengths`，改变「边库的文件集合」。

        位置钉在 `_before_commit()` 里、`_fsync_pending()` **之前**：数据先落盘、再换提交点。

        ## 先算完两份字节，再动盘

        `_VERSION_REC.pack(...)`、`_version_index_line(...)`、排序键全都在**第一次 `_append_bytes` 之前**算出来：这样这个函数自身能抛的只剩 I/O。反过来（先追加 `versions.log`，再在排序里抛）就只剩「靠外层 `_rollback` 截字节」一条路，而那种失败的读数与「写成功了」在盘上分不开。

        ## 一笔里**不许混两个 `seq`**（`seq = 0` 的迁移基线也不许掺进来）

        写侧把**整笔**当成一个有序 run，而 `rebuild_version_index()` 按「**相邻同 seq**」切 run。同一笔里出现两个 `seq` 时两种切法给出不同顺序 ⇒ `rebuilt != first`。迁移基线本来就不该与正常提交同笔，所以这里**拒掉**。
        """
        if not self._pending_versions:
            return
        seqs = sorted({item.seq for item in self._pending_versions})
        if len(seqs) > 1:
            raise ValueError(
                f"这一笔登记了两个不同的 seq：{seqs}——写侧把整笔当一个有序 run，而 "
                f"`rebuild_version_index` 按『相邻同 seq』切 run ⇒ 两种切法会给出不同的 "
                f"{VERSIONS_BY_KEY} 字节（`rebuilt != first`），而且**不报错**。"
                f"迁移基线（`seq = 0`）请单独提交一笔，别与正常提交混在同一笔里")
        blob = b"".join(
            _VERSION_REC.pack(KIND_CODE[item.kind], item.seq, item.start_row, item.n_rows)
            for item in self._pending_versions)
        ordered = sorted(self._pending_versions,
                         key=lambda item: (item.kind, item.key, item.start_row))
        text = "".join(
            _version_index_line(item.kind, item.key, item.start_row, item.n_rows, item.seq)
            for item in ordered)
        self._append_bytes(VERSIONS_LOG, blob)
        self._append_bytes(VERSIONS_BY_KEY, text.encode("utf-8"))

    def _append_commit_stamp(self, seq: int, at: int) -> None:
        """把「`seq` 这一笔在 `at` 被提交」写进 `commits.log`（**提交之前**，恰好一行）。

        记录是 16 B `<Qq>`（`seq:u64 + committed_at:i64` 秒级 epoch），**没有文件头**，所以第一笔就是 16 B。直接走 `_append_bytes`：它已经做了 `ab + flush + fsync + _note`，这里**不要**再手工 `_note` 一次（记两次会让提交点里那个长度指错字节）。

        ## 它**不可重建**

        提交时间事后推不出来（`versions.log` 只有号、`commit.json` 只有 HEAD）⇒ 它与 `versions.log` 同级，是**事实来源**：进 `lengths`、`_recover` 截到 `lengths`、回滚时被同一份 `_pending` 截掉。

        **`max(seq)` 恒等于 `head` 的理由**：本文件只记**成功的**提交。一笔回滚掉的事务写下的那 16 B 会被截掉，而它用掉的那个号**不会被「换一个新的」**——`_rollback()` 清空 `_pending_seq`，下一次 `_begin()` 重新取 `next_seq`（提交点在回滚里没动）⇒ **同一个号被复用**。所以文件里的号 = 成功提交的号 = `head`（或迁移基线的 `0`）。加载时对不上就 `Corrupt`。

        ## 两个参数为什么要调用方给

        迁移基线那一行（`seq = 0`）是**离线**写的：那一刻没有事务在飞，调用方**知道**号是 0、时间是迁移那一刻的墙钟。所以号与时间都由调用方给，本函数只管「写成一条记录、进 `lengths`」。

        ⚠️ **写基线时必须直接调本函数、不能再经 `_before_commit()`**：后者自己也会写一行，两个入口叠在一起会让**一笔提交写两行**（`max(seq)` 仍对、行数多一行）。

        ⚠️ **每一个真实提交都必须调用它一次**（调用点在 `_before_commit()`）。漏掉**最后一笔**最响：`max(seq) != head` 会让下次开库直接 `Corrupt`。漏掉**中间某一笔**则只有「行数 == 提交次数」对不上——而这条判据只能留在**用例级**：它的第二见证是「提交次数」，而**本模块没有这个数**（`head` 不是次数，允许空洞）⇒ `len == head * 16` **不是格式不变量**，补成开库期检查会把合法库判成 `Corrupt`。
        """
        self._append_bytes(COMMITS_LOG, _COMMIT_REC.pack(seq, at))

    def _seq_of_this_commit(self) -> int:
        """这一笔提交会用掉的那个号（= `_commit_atomically()` 随后写进 `head` 的那个）。

        ## 只有一个来源：提交点里的 `next_seq`

        `_begin()` 就是从这个数取的，而提交点在事务里不动 ⇒ 两者**必须相等**。所以这里只算一次、顺手断言：`_pending_seq` 只能是 `None`（离线写）或与它相等；**不等就当场抛**，别等下次开库才以 `Corrupt` 的形式炸出来（那时的现场已经被 `_recover` 的截断搅过了）。
        """
        seq = self._committed.next_seq
        if self._pending_seq is not None and self._pending_seq != seq:
            raise RuntimeError(
                f"这一笔分配到的号 {self._pending_seq} 与提交点里的 next_seq {seq} 不一致"
                f"——`_begin()` 之后提交点被换过（不该发生）。继续写会让 `commits.log` "
                f"的号凭空跳一格，而 `max(seq) != head` 要到**下次开库**才以 `Corrupt` "
                f"的形式炸出来")
        return seq

    @property
    def next_seq(self) -> int:
        """**下一个要分配的提交号**（从 1 起；`0` 只留给迁移基线）。

        它是提交点里的读数，不是「提交次数」。**本模块写出的**状态恒满足 `next_seq == head + 1`（写提交点只有 `create()` 与 `_commit_atomically()` 两处）；但 `next_seq` **必须从提交点读**，因为**外来的或未来的**库可能有空洞（作废的号不回填）。**不许**用 `head + 1` 推它。
        """
        return self._committed.next_seq

    @property
    def head(self) -> int:
        """**已提交的最大 `seq`**。空库（还没有任何提交）⇒ `0`。

        **本模块写出的**状态恒差 1；但 `head` **必须从提交点读**，因为**外来的或未来的**库可能有空洞（允许 `head < next_seq - 1`）。**不许**用 `next_seq - 1` 代替 `head`。
        """
        return self._committed.head

    def _recover(self) -> None:
        """打开库时**只认提交点**：比它长的部分截掉，比它短的部分如实报出来。

        两种残留分开记，因为它们是两件事：**尾巴**（比提交点多）＝ 崩在提交之前的孤儿，截掉即可，**不是损坏**；**短**（比提交点少）＝ 提交过的字节不见了，这是真丢数据，不截、只报。

        行段短了的话连报都轮不到 `verify()`：`RowSegment` 自己会**拒绝打开**，所以那种情况在**打开库**时就报出来了。向量段没有那层校验，所以它走 `recovered_short` + `verify()` 的 `structural`。

        ## 两种模式（`recover=`）

        * `truncate`（缺省）：按提交点截掉 `size > want` 的尾巴，读数照记；
        * `report`（快照/诊断）：**一个字节都不写**——只把「会截掉多少」记进 `recovered_tails`。顺序是 `names` 的 `sorted(...)` 顺序 ⇒ 同一份坏库两次打开给出**逐项相同**的读数。

        ## report 的读数是**某一瞬间**的（这正是不取锁的代价）

        report 模式**不取目录锁**：它要能打开一个正被写进程占着的库做诊断，而「开库前后逐文件字节相同」也不允许它写 `LOCK` 的持有者记录。代价是它看到的是**读到那一刻**盘上的状态，**可能反映并发写者的中间态**；同一个目录隔一会儿再 report 一次，读数**可以不同**。它不是一个一致视图。

        ## report 读不了「有尾巴的段」的行（只能看 tails 报告）

        如果某个 kind 的 `<kind>.rows` 有 `size > want` 的尾巴，report 模式**不截**它——而 `RowSegment._scan()` 会扫**整份文件**、在尾巴上解析失败 ⇒ 对那个 kind 调 `all_rows` / `rows_in` / `get_row` / `verify` 会抛 `ValueError`。这是 no-truncate 的**直接后果**：诊断这类库请只看 `recovered_tails` / `recovered_short`，或者用 `recover='truncate'` 打开一份副本（活库请不要这么做）。

        ## 墓碑文件：**先验指纹、再决定要不要截**

        `.del` 进了 `_tracked_names()`，而旧格式的 `.del`（v1：裸 `u32`、写在提交之后、从不 `_note`）在 `lengths` 里**没有键** ⇒ `want = 0`。若照「比提交点长就截」先截，整个墓碑文件会在 `RowSegment` / `GraphSegment` 看到它**之前**变成 0 字节（而 0 字节又被当成正常中间态）⇒ 被删的行/边**复活**，而那两条旧格式 `UNSUPPORTED_FORMAT` 分支在唯一真实入口上**永远到不了**。

        所以 `size >= 4` 的 `.del` 先读前 4 字节、按族对头（行 `b'SDB\\x02'` / 边 `b'SDB\\x01'`）：头不对 ⇒ `UnsupportedFormat`（**不截、不写任何字节**）；头对（v2 的未提交尾巴）才按 `want` 截。

        ## 「不写任何字节」只指**被命中的那个文件**（字节边界）

        `names` 是 `sorted(...)` 顺序遍历的：**排在坏 `.del` 之前**的文件，它的未提交孤儿尾会**先**被截回提交点。所以「不截、不写任何字节」**不是**「整条开库路径一个字节没动」这种全局断言——它只对被命中的那个 `.del` 成立；先被截的都是未提交孤儿尾（不丢数据）。

        ## 已知盲区：v2 坏头 + `lengths` 没键 ⇒ 会走到「旧格式」那一句

        正常写入路径**不可达**（v2 的 `.del` 每次追加都 `_note`，键一定在 `lengths` 里）。但若有人手工把键删掉、又把 v2 的头改坏，报错会说「这是旧格式」——那时「提交点里没有它的长度」为真，而「它是 v1」**无法证实**。这里如实**登记为已知盲区**，不为它加第三个分支。

        ## 报错话术按「`lengths` 里有没有这个键」分两种

        `.del` 的键**不在** `lengths` 里 ⇒ **旧格式**（v1 的裸 u32、没有 4 B 头）；键**在** `lengths` 里 ⇒ **头损坏**：它本来是 v2 的 `.del`，只是前 4 字节不是族头。两种都**不截**。把所有坏头一律说成「旧格式 + `lengths` 里没有它」是**假诊断**。

        ## 派生索引的截断：**截到 `lengths`**，换行只作校验

        `versions-by-key.tsv` 是文本行 ⇒ 它还有一个「提交点落在行中间」的可能。照「最后一个换行」截会**保留提交点之外的行**，与本模块所有文件的读取入口口径相反。所以：**截到 `lengths`**；落在行中间 ⇒ `Corrupt`（截到行边界 = 收下没提交的行，截到 `lengths` = 留下半行，两条路都错）。

        ## 已知边界：1–3 B 的旧 `.del` 残片仍被静默截 0（**不假装已覆盖**）

        守卫的条件是 `size >= 4`。所以 1–3 B 的旧格式残片**不**走 `UNSUPPORTED_FORMAT`，而是按「比提交点长」截成 0。v1 的记录是 4 B 裸 u32 ⇒ 1–3 B 里没有一条完整记录可言，功能损失为零；这条边界**如实记下**，不给它一条并不存在的判据。
        """
        # **接线点①**：恢复也要在锁里（可重入——开库已经长持，这一层只加计数、不碰内核）。它挡的是「恢复与另一笔写在飞的
        # 事务交错」：`_recover` 会截文件。**还没有 `schema.json` 的目录不是库**：那时没有锁可进、也不许凭空造一把。
        nested = self._lock.held
        if nested:
            self._acquire_lock()
        try:
            self._recover_body()
        finally:
            if nested:
                self._lock.release()

    def _truncate_to_lengths(self, name: str) -> int:
        """把 `name` 截回**提交点里记的字节数**，返回截掉了多少（`0` = 一个字节都没动）。

        ## 为什么抽出来：三处截断必须逐字相同

        `_recover_body()`（开库）、`_drop_orphan_tails()`（每次 `_begin`）、`_rollback_body()`（进程内失败）都在做同一件事。三处各写一遍 `os.truncate(path, lengths.get(name, 0))` 的后果是：缺键时的默认值、「文件不在」的处理、以及 `size <= want` 时动不动手，这三件事会在三处慢慢漂；而漂出来的症状是「同一批字节在某个入口还在、换一个入口就没了」。

        ## 门（形状门）加在**调用方**，不在本函数

        本函数只回答「提交点记的是多少字节」，**不判断「这个长度读不读得到」**：`_recover_body()` 的门在**截之前**（`size < want` ⇒ `recovered_short`，墓碑族头 / `versions-by-key.tsv` 行边界两条校验也在那里）；`_drop_orphan_tails()` / `_rollback_body()` 只在 `size > want` 时被调用，它们的门在上游——`want` 来自提交点，而「提交点里那些字节读不读得到」由读口的形状门负责。这两处**不做诊断**、只把字节截回去：诊断已经在开库时报过，重复报会把一次损坏说成两次。

        ⚠️ `size <= want` 时**不截**，尤其**不把短文件补长**：`os.truncate` 在 `want > size` 时是按零字节**扩展**文件，那会凭空造出一段「提交点说该有、其实没写过」的字节。
        """
        path = self.path / name
        want = self._committed.lengths.get(name, 0)
        size = path.stat().st_size
        if size <= want:
            return 0
        os.truncate(path, want)
        return size - want

    def _recover_body(self) -> None:
        """`_recover()` 的正文（进到这里时目录锁已经拿着）。拆成独立方法只为不动下面正文的缩进：`A_RECOVER_BODY` / `A_RECOVER_TAIL` 两条变异锚点就是这些行的原文。"""
        names = sorted(set(self._tracked_names()) | set(self._committed.lengths))
        for name in names:
            path = self.path / name
            if not path.is_file():
                # **提交点说有、盘上没有** ⇒ 真丢东西，记进 `recovered_short`（不许静默跳过）。`.del` 进了 `lengths` 之后，
                # 这一格的含义是「**提交过的墓碑整份消失**」⇒ 被删的行/边静默复活，而唯一能发现它的是重开之后的 `verify()`。
                want = self._committed.lengths.get(name)
                if want is not None:
                    self.recovered_short.append((name, want))
                continue
            want = self._committed.lengths.get(name, 0)
            size = path.stat().st_size
            if name.endswith(TOMBSTONE_SUFFIX) and size >= 4:
                # **旧格式墓碑：先验头，再决定要不要截**（见 docstring 那一节）。
                with open(path, "rb") as handle:
                    head = handle.read(4)
                expected = (ROW_TOMBSTONE_HEADER
                            if name.endswith(f"{ROW_SUFFIX}{TOMBSTONE_SUFFIX}")
                            else EDGE_TOMBSTONE_HEADER)
                if head != expected:
                    # 话术按「`lengths` 里有没有这个键」分两种：两者都是「读不了」，但一个是版本不认识（v1 旧格式）、
                    # 一个是**已提交的 v2 墓碑头损坏**。无条件写「这是旧格式」会在后一种上是**假诊断**。
                    if name in self._committed.lengths:
                        why = (
                            f"这是**头损坏**：`lengths` 里有它的长度"
                            f"（{self._committed.lengths[name]} 字节），说明它本来是 v2 的 "
                            f"`.del`，但前 4 字节不是本族的文件头")
                    else:
                        why = (
                            f"这是**旧格式**（v1 的裸 u32 记录，没有 4 B 头）——这个库的"
                            f"提交点里也没有它的长度（`lengths` 里没有 {name}）")
                    raise UnsupportedFormat(
                        f"UNSUPPORTED_FORMAT：墓碑文件的格式不认识：{name} 的前 4 字节"
                        f"不是 {expected!r}（收到 {head!r}）——{why}。本版本只认 "
                        f"`_DEL v2`（4 B 头 + 定长记录），**不会把它截成 0**（那会让被删的"
                        f"行/边复活）。要接着用必须**从 raw 重建**。"
                        + rebuild_placeholder_note())
            # **`versions-by-key.tsv` 先验边界再截**：两条分支都要走它——`size > want` 要截（截点必须落在行边界上），而
            # **`size == want` 落在行中间也得拒**：不校验这一格就会静默收下半行，下一次提交把新行接在半行后面，再下次开库
            # 报「不是 5 段」，把病因诊断成「列数不对」。写在这里（`if size > want:` **之前**）是为了不动下面那一段——它是
            # 变异体的锚点原文（`A_RECOVER_BODY`）。
            if name == VERSIONS_BY_KEY and 0 < want <= size:
                self._check_version_index_boundary(path, want)
            if size > want:
                # **report 模式只写读数、跳过 `os.truncate`**：`recovered_tails` 在那里的含义是「**会**截掉多少」，不是
                # 「已经截了多少」。⚠️ `want == size` 时两个分支都不进 ⇒ 不会报 0：那一格是**无需截断**，报个 0 会让
                # 调用方把一份干净的库看成「有孤儿尾巴」。
                if self.recover != "report":
                    self._truncate_to_lengths(name)
                self.recovered_tails.append((name, size - want))
            elif size < want:
                self.recovered_short.append((name, want - size))

    def _check_version_index_boundary(self, path: Path, want: int) -> None:
        """截 `versions-by-key.tsv` 之前先验：提交长度必须落在**行边界**上。

        换行符只作**校验**，不决定截多少——按「最后一个换行」截会**保留提交点之外的行**，让「读取入口只有提交点」这句话失效。

        `lengths` 落在行中间时两条路都错（截到行边界 = 收下没提交的行；截到 `lengths` = 留下半行，下一次提交会把新行接在半行后面）⇒ **只能 `Corrupt`**。

        ⚠️ 调用点在 `size >= want` 那一格**两个分支都**调它：`size == want` 时虽然不截字节，但「提交长度落在行中间」是同一件损坏。
        """
        with open(path, "rb") as handle:
            handle.seek(want - 1)
            boundary = handle.read(1)
        if boundary != b"\n":
            raise Corrupt(
                f"CORRUPT：{path.name} 的提交长度 {want} 落在行中间（第 {want} 个字节是 "
                f"{boundary!r}，不是 b'\\n'）——读取入口只有提交点，而这个提交点不落在"
                f"行边界上：截到行边界会收下没提交的行，截到 {want} 会留下半行。"
                f"要接着用必须从 {VERSIONS_LOG} + 行段重建这份派生索引"
                f"（`MultiModelStore.rebuild_version_index`）")

    def _load_edge_segments(self) -> None:
        """打开库时把**盘上已有的边段**接进来。

        不接的后果是**静默**的：一个只有边的库 `verify()` 会一条图投影都不看，而报告上看起来是「验过了、没问题」。名字不在 `EDGE_KINDS` 里的段不接（不知道它是什么关系），但**记下来报出去**——「盘上有东西我没认出来」与「盘上没有东西」不能长得一样。
        """
        for path in sorted(self.path.glob(f"*{EDGE_SUFFIX}")):
            relation = path.name[: -len(EDGE_SUFFIX)]
            if not relation or relation not in EDGE_KINDS:
                self.unregistered_edges.append(path.name)
                continue
            self._graph_segs[relation] = GraphSegment(path, create=False)

    def _drop_orphan_tails(self) -> None:
        """把盘上**超出提交点**的字节先截掉。**正常路径上这里恒等于零。**

        上一次硬崩留下的尾巴只会被 `_recover` 处理，而 `_recover` 在打开时跑过一次；还留着的话说明有人绕过对象改了文件（或者上一次回滚自己失败了）——那时「接着往后追加」会让新数据贴在一段**不属于任何提交**的字节后面。
        """
        dropped = False
        for name in self._tracked_names():
            path = self.path / name
            if not path.is_file():
                continue
            if self._truncate_to_lengths(name):
                dropped = True
        if dropped:
            self._forget_segments()

    def _rollback(self) -> None:
        """**进程内失败**：这一笔写下的字节全部截回提交点，内存里那半个状态一起丢掉。

        与「进程被杀」是同一件事的两个时刻（那一边归下一次打开的 `_recover`）。没有这一步，「写完行投影之后炸掉」会留下一条**只在文件里、不在提交点里**的行——拓扑上它与「提交过的行」长得一模一样，只有读侧按提交点切才分得开。

        **还锁必须在 `finally` 里**：正文会截文件、重开段、读边段，任何一步抛异常都不能跳过还锁——否则 `_txn_lock` 停在 True、`lock_depth` 永远多一层（后续读数的判据全失真）。
        """
        try:
            self._rollback_body()
        finally:
            # **失败路径的还锁**：与 `_commit_atomically()` 的还锁配对，只做一次（`_release_txn_lock` 自己按窗口标志判）。
            self._release_txn_lock()

    def _rollback_body(self) -> None:
        """`_rollback()` 的正文（拆出来只为让还锁进 `finally`，不动下面行的缩进）。"""
        for name in sorted(self._pending):
            path = self.path / name
            if path.is_file():
                self._truncate_to_lengths(name)
        self._pending.clear()
        # 这一笔分配到的号**作废**（未提交的分配在回滚时作废，已提交的永不重用）。不重置也不会立刻出错（下一次
        # `_begin` 会覆盖它），但留着一个「属于已回滚那一笔」的号，等于让下一次没有事务的写悄悄用旧坐标。
        self._pending_seq = None
        self._pending_dim = None
        self._pending_dead = set()
        self._pending_nodes = None
        # **本笔登记的版本区间一起作废**（`_commit_atomically` 之后的那一处也清，两处缺一不可）。不清这一处 ⇒ 下一笔把
        # **已回滚那一笔**的版本行写进事实来源：行已经截掉了，`versions.log` 里却多一条区间 ⇒ `Σ n_rows` 比实际行数多，
        # 而 `verify()` 不看 `versions.log` ⇒ **绿着错、零判据**。
        self._pending_versions.clear()
        self._forget_segments()
        # **在 `_forget_segments()` 之后**清空进程内墓碑：`_forget_segments()` 会把**当前段对象内存里的**墓碑抄进
        # `_row_tombstones`（重开段时 `_restore_tombstones` **只放回内存，不写盘**），先清后抄 = 白清。这一笔写下的
        # 墓碑字节已经被上面截回提交点，所以内存里也必须一起作废；而**提交过的**墓碑在盘上，重开段时会再读回来。
        self._row_tombstones.clear()

    def _forget_segments(self) -> None:
        """丢掉内存里的段对象（文件被截过之后它们的行偏移/端点表都不作数了）。

        重开之前先把**进程内墓碑**抄下来（`death_seq_of` 是公开读数）：丢了它等于把之前删掉的行「复活」，而 `verify()` 会把那件自己造出来的事报成缺口。**`death_seq` 必须一起抄**（形状 `{行号: seq}`）：只抄行号的话，重放回去的墓碑就没有序号，`row_dead_seq()` 从此返回 0——静默归零，不报错。
        """
        for kind, segment in self._rows.items():
            kept: dict[int, int] = {}
            for row_id in range(len(segment)):
                death_seq = segment.death_seq_of(row_id)
                if death_seq is not None:
                    kept[row_id] = death_seq
            self._row_tombstones[kind] = kept
            segment.close()
        self._rows.clear()
        for segment in self._graph_segs.values():
            segment.close()
        self._graph_segs.clear()
        # 盘上的边段**重新接回来**（截过之后它们的端点表要从文件重建）：不接回来的话，一次失败的回滚会让 `verify()` 从此看不见图那一侧。
        self._load_edge_segments()
        # 回滚把这一笔写下的字节**截掉了** ⇒ 缓存与增量表都必须丢：增量里那些节点号从没提交过（`rollback` 之后它们
        # **必须不可见**），而缓存描述的是提交点那一份。
        self._forget_read_caches()

    def _fsync_pending(self) -> None:
        """把这一笔写过的**数据文件**压到盘上（提交点随后才换）。"""
        for name in sorted(self._pending):
            path = self.path / name
            if path.is_file():
                with open(path, "r+b") as handle:
                    handle.flush()
                    os.fsync(handle.fileno())

    def _tracked_names(self) -> list[str]:
        """提交点管得到的**追加式投影文件**：行段 / 向量段（三份：`.seg`、`.ids`、`vector_dead.log`）/ 节点映射 / 边段 / **两族墓碑（`<段名>.rows.del` 与 `<关系名>.del`）** / **两份版本账** / **`commits.log`**。

        B+ 树索引**不在里面**：它是派生结构（随时能从行段重建，也随时会少一条而被 `verify()` 报出来）。把它塞进提交点，等于让「索引与数据必须一起换」——硬绑在一起只会让每一次写都变成一次整库提交。

        `versions.log` **在**里面：它是事实来源（行段没有 `seq` 列 ⇒ 不可重建）。`versions-by-key.tsv` **也在**：虽然可重建，但它是「按 key 反查」的读入口，不进 `lengths` 的话每次重开都会被当成孤儿尾巴截成 0。

        `vector_dead.log` **也在**：死行是**事实**（「这一行被换掉过」），不是派生结构 ⇒ 它必须在提交点里，而且每次追加之后都要 `_note()`。不进 `lengths` 的话 `_recover` 会取到 `want = 0` 把它截成 0 ⇒ 死行**复活**，而 I-MODEL（「同一身份恰好一行活向量」）要靠它才成立。

        `commits.log` **也在**：提交时间事后推不出来 ⇒ 事实来源。不进这里的话 `orphan_tail_bytes()` / `_drop_orphan_tails()` 都**看不见**它。

        ⚠️ **固定名这一段必须留在 `if is_file()` 里面**：无条件 append 会让 `_load_commit()` 的**空目录分支**（它对每个 tracked 名 `stat()`）抛 `FileNotFoundError`——而那个分支是「第一个库能建出来」的唯一路径。

        ## 边族**不能**用 `*.del` 去 glob

        行墓碑叫 `<段名>.rows.del`，边墓碑叫 `<关系名>.del`（如 `follow.del`）——`*.del` 会把行墓碑一起抓进来。所以边族从 `*.edges` 枚举、剥掉 `.edges` 再拼 `.del`，与 `GraphSegment._del_path` **同一套拼法**。
        """
        names: list[str] = []
        for path in sorted(self.path.glob(f"*{ROW_SUFFIX}")):
            names.append(path.name)
            # `<段名>.rows` ⇒ `<段名>.rows.del`（与 `RowSegment._del_path` 同一个拼法）
            del_name = path.name + TOMBSTONE_SUFFIX
            if (self.path / del_name).is_file():
                names.append(del_name)
        for path in sorted(self.path.glob(f"*{EDGE_SUFFIX}")):
            names.append(path.name)
            # `<关系名>.edges` ⇒ `<关系名>.del`（与 `GraphSegment._del_path` 同一个拼法）
            del_name = path.name[: -len(EDGE_SUFFIX)] + TOMBSTONE_SUFFIX
            if (self.path / del_name).is_file():
                names.append(del_name)
        for fixed in (VECTOR_FILE, VECTOR_IDS, VECTOR_DEAD, NODE_FILE,
                      VERSIONS_LOG, VERSIONS_BY_KEY, COMMITS_LOG):
            if (self.path / fixed).is_file():
                names.append(fixed)
        return names

    def orphan_tail_bytes(self) -> int:
        """盘上**超出提交点**的字节总数。正常路径上恒为 0（提交或回滚，二选一）。

        **它是「回滚真的发生了」的正面读数**：只看 `get_row(…) is None` 的话，「什么都没写」与「写了又截掉」在读数上一模一样——而这两件事差得很远。
        """
        total = 0
        for name in self._tracked_names():
            path = self.path / name
            if path.is_file():
                total += max(0, path.stat().st_size - self._committed.lengths.get(name, 0))
        return total

    # ------------------------------------------------------------ 向量投影（spec §5.1）

    @property
    def vector_space_dim(self) -> int | None:
        """这个库的向量空间有多大（**第一条向量定的**，spec §5.1）。还没有向量 ⇒ `None`。

        **为什么要有这个公开的只读口**：维度是**库的属性**，不是调用方的默认值——查询侧要按库记录的那个数去建 `HashingEmbedding`。没有这个口，调用方只有两条路：去开 `commit.json`（把提交点的格式知识**抄第二份**），或者自己猜一个维度（真库 128 维、CLI 猜 512 维，实测就死在那一格）。

        它只是 `_current_dim()` 的**只读**门面：写事务在飞时读到的也是本次事务已经写下的那个维度——两个读数要是不同，「按库的维度建模型」与「写第一条向量时的校验」就会各说各话。
        """
        return self._current_dim()

    def _current_dim(self) -> int | None:
        """这个库的向量维度（**第一条向量定的**）。还没有向量 ⇒ `None`。"""
        return self._pending_dim if self._pending_dim is not None else self._committed.vector_dim

    def _committed_lines(self, path: Path) -> list[str]:
        """读一个投影文件里**已提交**的那一段，按行切开。

        **提交点是唯一的读取入口**：超出提交点的字节属于**还没提交**的那一笔，读它等于让「未提交的写」从读侧看得见——而本批自己的写由增量表提供。

        这条口径也是「缓存 = 已提交状态」这个不变量的**保证**：缓存只在 `_forget_read_caches()` 里被丢掉，而它每次重建时读的都是提交点那一段，所以它永远不可能含本批的行（含了的话，行号会错位一格，而错位的行读出来是**别人的向量**）。

        提交点里没有这个名字 ⇒ **0 字节**（这个文件在提交点那一刻还不存在/还是空的）——与 `_recover()` 逐字同一个口径。**没有提交点**的库只有「空目录」一种还能开：那一支里根本没有 `vectors.ids` 可读。
        """
        want = self._committed.lengths.get(path.name, 0)
        with open(path, "rb") as handle:
            blob = handle.read(want)
        return blob.decode("utf-8").splitlines()

    def _check_vector_ids(self, lines: list[str]) -> None:
        """`vectors.ids` **已提交那一段**的记录契约（spec-1 §4.2），开库时查一次。

        ## 查什么

        1. **必有键**：每行都有 `kind` / `src_id` / `born_seq`——缺哪个**点名哪个**。**只有「`kind`/`src_id` 都在、只缺 `born_seq`」** 才是迁移基线之前的形状 ⇒ `UnsupportedFormat` + 重建命令；**缺 `kind` 或 `src_id` 时**是记录本身坏了 ⇒ 普通 `ValueError`，**不给**重建提示；
        2. **`born_seq` 是非负整数**（`bool` 单独挡）；
        3. **键集全库一致**：`n` / `vector_text_sha256` / `truncated` 这些可选键的有无在一段字节里只能有一种取值。混着写会让「读侧按 `n is None` 判 1:1」静默走错分支——两种写法都「读得懂」，只是答案不一样。

        ## 为什么缺 `born_seq` 不许当 0

        `seq = 0` 只留给**迁移基线**。把缺的键读成 0，等于宣布「所有老向量在版本化之前就有」——于是 `AS OF 0 == 默认读` 恒真，那条判据再也红不了。所以整库拒绝打开：**不许猜**。

        ## 为什么这条是 `UnsupportedFormat`（而不是普通 `ValueError`）

        spec-1 §3.4 要求「报错时给出**重建命令**」。真实老库（`format_version: 1` + `commit.json` 在 + 首行没有 `born_seq`）**有提交点**，所以它走的是这里，不是 `_load_commit` 的「没有提交点」那条 ⇒ 重建命令必须挂在这一条上。`UnsupportedFormat` 继承 `ValueError`，所以本来断 `ValueError` 的用例照样绿。

        调用点只有一处：`__init__` 里 `_recover()` 之后、`_sync_providers()` 之前。**不能只做在惰性缓存里**——开库路径不读 ids。

        ## 顺手把解析结果留给 `_committed_vector_records()`

        这里解析的正是 `_committed_vector_records()` 要的那份东西（同一段字节、同一批行、同样
        跳过空行），以前**开库之后第一次读向量又把同一份 5 MB / 82,719 行重新解一遍**（大库实测 0.59 s）。

        **整段一次解析**：把已提交的这几行拼成一个 JSON 数组（`"[" + ",".join(lines) + "]"`），
        大库 82,719 行实测逐行 `json.loads` 105 ms → 整段 56 ms。整段成功后就逐条做**同一套**校验；
        整段失败（有一行不是合法 JSON、或夹着空行让拼接出的数组不成立）**退回逐行解析**——退化的
        那一支与改动前逐字相同，所以「第 N 行不是合法 JSON：…」的原文报错一个字不变。

        校验通过之后把列表写进 `_vector_ids`（`_committed_vector_records()` 的缓存槽）⇒ **一次开库内
        `vectors.ids` 只解析一遍**。**校验中途抛错时不写**（槽仍是 `None`）：坏库不能留下半个解析结果。
        只在这条路径上填，是因为它读的确定是**提交点那一段**（`self._committed_lines()`）；换一个 `lines`
        来源的调用方不许复用这份缓存。
        """
        path = self.path / VECTOR_IDS
        required = ("kind", "src_id", "born_seq")
        required_set = frozenset(required)
        bulk: list | None = None
        # 先做一次**逐字面**的形状预判：这个文件的每一行都是一条 JSON **对象** ⇒ 必须以 `{` 开头。
        # 有一行不是（坏行 / 空行 / 别的 JSON 值）就直接走逐行退化：整段拼出来再解析的话，坏行
        # 之前的半个文件会被白解一遍（大库坏行在中间时实测多花 0.2–0.4 s），而两种走法的报错
        # 与 `records` 内容**逐条相同**。合法文件上这一轮预判只占几毫秒。
        if lines and all(line.startswith("{") for line in lines):
            # **整段解析**：行与行之间用逗号拼成数组。
            try:
                bulk = fastjson.loads("[" + ",".join(lines) + "]")
            except (json.JSONDecodeError, ValueError):
                bulk = None
        if bulk is not None:
            pairs = enumerate(bulk, 1)
        else:
            parsed: list[tuple[int, dict]] = []
            for line_no, line in enumerate(lines, 1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        f"{VECTOR_IDS} 第 {line_no} 行不是合法 JSON：{exc}（{path}）") from exc
                parsed.append((line_no, item))
            pairs = parsed
        keys: set | None = None
        keys_line = 0
        records: list[dict] = []
        for line_no, item in pairs:
            if not isinstance(item, dict):
                raise ValueError(
                    f"{VECTOR_IDS} 第 {line_no} 行不是一个对象（每行是一条身份记录）："
                    f"{lines[line_no - 1]!r}（{path}）")
            item_keys = item.keys()
            if not item_keys >= required_set:
                missing = [name for name in required if name not in item]
                # **判据是「缺的是哪些键」，不是「缺集里有没有 born_seq」**：`{}` 和 `{'kind': 'question'}` 也缺 `born_seq`，
                # 但它们是**记录本身坏了**。只有 `kind`/`src_id` 都在、**只**缺 `born_seq`，才说明那是版本化之前写下的身份行。
                shape_missing = [name for name in missing if name != "born_seq"]
                if not shape_missing and "born_seq" in missing:
                    # **这才是真实老库走的那一条**：一份 `format_version: 1` 的库有 `commit.json` ⇒ 它根本走不到 `_load_commit`
                    # 的「没有提交点」分支。重建命令只挂在那条上的话，真实路径上就没有命令。
                    raise UnsupportedFormat(
                        f"{VECTOR_IDS} 第 {line_no} 行缺 {', '.join(missing)}：每行必须有 "
                        f"{' / '.join(required)}（spec-1 §4.2）——**`born_seq` 是迁移基线"
                        f"之后才有的坐标**，缺它说明这个库是**迁移基线之前**建的，"
                        f"把它当 0 会让「AS OF 0 == 默认读」恒真（D-10），所以整库拒绝打开"
                        f"（{path}）。" + _rebuild_hint())
                if missing:
                    # `kind` / `src_id` 缺了是**记录形状坏了**，与版本无关：没有重建命令可给。
                    raise ValueError(
                        f"{VECTOR_IDS} 第 {line_no} 行缺 {', '.join(missing)}：每行必须有 "
                        f"{' / '.join(required)}（spec-1 §4.2）——缺 `kind`/`src_id` 是"
                        f"**记录本身坏了**，与版本无关：请修/删那一行，不按旧库处理（{path}）")
            born = item["born_seq"]
            # **快路径不构造那句 `where`**（82,719 行时它值 20 ms 量级）：合法形态（`int`、非负）直接过；
            # 不合法时才交给 `_check_count()`，报错措辞与原来逐字相同（`bool` 也在那里被单独挡下）。
            if type(born) is not int or born < 0:
                _check_count(born, where=f"{VECTOR_IDS} 第 {line_no} 行的 born_seq")
            if keys is None:
                keys, keys_line = set(item), line_no
            elif item_keys != keys:
                item_set = set(item)
                differing = sorted(str(name) for name in keys ^ item_set)
                raise ValueError(
                    f"{VECTOR_IDS} 里出现了两个版本的**键名**（字段集不一致）："
                    f"第 {keys_line} 行是 {sorted(map(str, keys))}，"
                    f"第 {line_no} 行是 {sorted(map(str, item))}，"
                    f"差的是 {', '.join(differing)}——一段字节里不许混着两个字段集："
                    f"读侧按 `n is None` 判 1:1，混着写会静默走错分支"
                    f"（spec-1 §4.2 判据 4）（{path}）")
            records.append(item)
        # **解对了才写缓存**（见 docstring 最后一节）：`_vector_keys` 是它的派生副本，必须一起失效。
        self._vector_ids = records
        self._vector_keys = None

    def _committed_vector_records(self) -> list[dict]:
        """`vectors.ids` 里**已提交**的身份记录（一行一条 JSON，`dict`）。**唯一的解析者**。

        口径见 `_committed_lines`：读的是提交点那一段，不是整个文件。缓存是 `_vector_ids`——**不给同一件事另开第二个槽**：`_append_vector` 用「已提交行数 + 本批行数」算新行号，漏清一个槽 ⇒ 提交之后行号**重复** ⇒ 同一个行号被两行向量占用，读到别人的向量而不报错。

        **提交成功之后**不整份重读：`_restore_read_caches_after_commit()` 把本笔追加的那几行 `append` 进同一个列表（退化时由 `_forget_read_caches()` 置空、下一次读重读整段）。

        `_committed_vector_ids()` 从它派生（`EntityKey` 拼回）：名字与「每次调用算一次」的语义保留下来，`tests/test_batch_commit.py` 的 `vec_reads` 计数器 patch 的就是那个方法。
        """
        if self._vector_ids is None:
            path = self.path / VECTOR_IDS
            found: list[dict] = []
            if path.is_file():
                for line_no, line in enumerate(self._committed_lines(path), 1):
                    if not line.strip():
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"{path.name} 第 {line_no} 行不是合法 JSON：{exc}（{path}）") from exc
                    if not isinstance(item, dict) or "kind" not in item or "src_id" not in item:
                        raise ValueError(
                            f"{path.name} 第 {line_no} 行不是一个身份（要有 kind 与 src_id）："
                            f"{line!r}（{path}）")
                    found.append(item)
            self._vector_ids = found
            # 派生的 `EntityKey` 列表与它**同生共死**：这里新解出来一份，旧的那份就可能指向别的行号。
            self._vector_keys = None
        return self._vector_ids

    def _committed_vector_ids(self) -> list[EntityKey]:
        """`vectors.ids` 里**已提交**的身份表（一行一条 JSON）。从 records 派生，缓存同上。

        **返回值是缓存本身（不是副本）**：它是 `records` 的**下标等价物**（第 k 条记录的 `EntityKey`），与
        `_committed_vector_records()` 一样只有一份。调用方**只读**它（`_all_vector_ids()` 要拼本批的行，
        自己 `list()` 复制；其余调用点只迭代 / 取 `len`）。

        **为什么缓存这一份**：它原来**每次调用**都重建（大库 82,719 条 `EntityKey` ⇒ 0.81 s），而 `vector_rows` /
        `vector_live_rows` / `_committed_vector_live_rows` 在一次读数里各问一遍。键（`_vector_ids`）换了它就
        必须换 ⇒ **三处一起动**：开库 `_check_vector_ids()` 填/清、`_forget_read_caches()` 置空、
        提交成功之后 `_restore_read_caches_after_commit()` 追加。只动一个会让「行号」与「身份」错开一格。
        """
        if self._vector_keys is None:
            self._vector_keys = [EntityKey(item["kind"], item["src_id"])
                                 for item in self._committed_vector_records()]
        return self._vector_keys

    def _read_vector_dead(self) -> set[int]:
        """按**提交点那一段**读 `vector_dead.log`，返回已提交的死行号集合。

        `want` **显式给 0**：`.get()` 不给默认值时返回 `None`，而 `None` 在本仓的读法里常表示「读整份文件」⇒ 事务进行中会把**没提交**的记录读进来。`_recover()` 已经按 `lengths` 截过，所以正常情况下 `len(blob) == want`；`size < want` 时由 `recovered_short` 报（真丢数据），这里不重复报。⚠️ 那只在开库那一刻成立：会话中途被外部截短不会报（读多少算多少）——已知边界，如实登记。

        `len(blob) % 20 != 0` ⇒ `Corrupt`：**加载**一个已存的文件只能拒绝，截掉残尾等于吞掉最后一条记录（少记一条死行 = 那一行向量**复活**）。`_recover` 那一侧的截断是设计（按提交点截），两件事分开。

        解析与校验只有一份（`_read_vector_dead_entries`）：本函数是它的**集合视图**，带序号的那一半由 `vector_dead_records()` 取。
        """
        return {record.row for record in self._read_vector_dead_entries()}

    def _read_vector_dead_entries(self) -> tuple[VectorDeadRecord, ...]:
        """`vector_dead.log` **提交点那一段**的逐条记录（`row / born_seq / dead_seq`）。

        **唯一的解析点**：`_read_vector_dead()` 与 `vector_dead_records()` 都从它派生，所以「什么算已提交」「残尾怎么办」没有第二套口径。
        """
        path = self.path / VECTOR_DEAD
        want = self._committed.lengths.get(VECTOR_DEAD, 0)
        if not path.is_file():
            return ()
        with open(path, "rb") as handle:
            blob = handle.read(want)
        remainder = len(blob) % _DEAD_REC.size
        if remainder:
            # 报「**读到**的字节数」与「**提交长度**」两个数：文件短于 `want` 时它们不等，而只说「提交长度 17」是假诊断。
            raise Corrupt(
                f"CORRUPT：{VECTOR_DEAD} 读到 {len(blob)} 字节（提交长度 {want}），不是一条"
                f"记录（{_DEAD_REC.size} B）的整数倍——残尾 {remainder} 字节。加载一个已存的"
                f"文件只能拒绝：截掉残尾等于吞掉最后一条死行记录，那一行向量会**复活**"
                f"（spec-1 §4.2 / D-29：`_recover` 按提交点截，残尾只在加载这一侧报）"
                f"（{path}）")
        return tuple(VectorDeadRecord(*_DEAD_REC.unpack_from(blob, offset))
                     for offset in range(0, len(blob), _DEAD_REC.size))

    def vector_dead_records(self) -> tuple[VectorDeadRecord, ...]:
        """`vector_dead.log` 里**已提交**的死行记录（带 `born_seq` / `dead_seq`），按行号顺序。

        死行**序号**是对拍（`temporality_gaps`）与 `AS OF` 都要用的读数——「死在 0」与「刚死」在集合上分不开。口径与 `_committed_vector_dead()` 完全相同（同一个解析点、只读提交点那一段），差别只是它**不丢字段**。文件不存在 ⇒ 空元组。
        """
        return self._read_vector_dead_entries()

    def _load_vector_dead(self) -> None:
        """打开库时把死行表读一遍（**形状校验也在这里**，不等第一次读）。

        ## 死集的权威在哪

        **唯一权威是 `vector_dead.log`**。`commit.json.vector_dead` **不再写出**（删旧键与新增段必须在**同一笔提交**里换上去）——这一笔之后，提交点只管这个文件的**长度**，死行号本身只在这份文件里。

        调用点在 `__init__` 里、`_recover()` **之后**：`_recover` 先按 `lengths` 把提交点之外的字节截掉，这里读到的才是「已提交那一段」。惰性读会把「这个文件坏了」拖到第一次 `get_vector` 才炸。
        """
        self._committed_vector_dead()

    def _committed_vector_dead(self) -> set[int]:
        """**已提交**的死行号（`vector_dead.log` 的提交点那一段）。

        `vector_live_rows()` 与 `_vector_readings()` **共用**它，口径的差别在调用方：前者再并上本笔的 `_pending_dead`（本批刚死的行读侧要立刻看不见）；后者只算已提交的那一段。
        """
        if self._vector_dead is None:
            self._vector_dead = self._read_vector_dead()
        return self._vector_dead

    def _all_vector_ids(self) -> list[EntityKey]:
        """**已提交的 + 本批已追加的**身份表（顺序就是行号顺序）。

        读侧必须看得见后半段：`_append_vector` 自己在追加**之前**要问「这个身份的原来那一行是谁」，而本批刚追加的那些行**还没提交**。
        """
        out = list(self._committed_vector_ids())
        for key, _row in self._pending_vector_rows:
            out.append(key)
        return out

    def vector_live_rows(self) -> dict:
        """现在**活着**的向量行：`EntityKey → 行号`（被换掉的那些行不在里面）。

        死行进不了这里，死行表在 `vector_dead.log` 里——它是「同一个身份换一条向量」能落成一次提交的全部秘密：新行与「旧行记死」在同一个 `os.replace` 里换上去。

        **本批刚追加的行也要在这里**：`_append_vector` 在追加之前读的就是这个函数，看不见本批的行 ⇒ 同一身份在一批里写两次时 `old` 为 `None` ⇒ 不记死 ⇒ 提交后**两行活行**。行号取**追加那一刻**记下来的那个，不是「数一数缓存里有几行」——缓存里的行数是「已提交」的口径，拿它去推未提交行的行号，错一格就是别人的向量。
        """
        # **缓存**：这张表每次重建是 O(活向量数)，而查询路径上**每个候选**都要在它里面查一次（`get_vector()`、
        # `_score` 的候选查找、`_vector_first` / `vector_top_k` 的候选枚举）⇒ 不缓存时 `_score` 变 O(m·n)、
        # `_vector_first` 变**严格 O(n²)**（生产库实测：默认查询 1.913 s、`vector_first` **74.6 s**）。
        # 输入只有两样、两样都有明确的变更点 ⇒ 缓存是安全的：`_committed_vector_ids()`（本身已缓存）+ `_committed_vector_dead()`，
        # 以及本批增量 `_pending_vector_rows` / `_pending_dead`。**维护点三处，缺一会读到错的行号**：
        # `_append_vector()`（换行 → 就地写新行号）、`delete_many()`（删行 → 就地 `del`）、
        # `_forget_read_caches()`（回滚/退化 → 整份置空）。**提交成功之后不用动它**：本笔的换/删已经在
        # 写路径上落过了，它描述的内容从「已提交 + 本批」变成「新的已提交」，逐条相同
        # （`_restore_read_caches_after_commit()` 只按行号幂等复核一遍）。
        if self._vector_live is not None:
            return self._vector_live
        dead = self._committed_vector_dead() | set(self._pending_dead)
        out: dict = {}
        for row, key in enumerate(self._committed_vector_ids()):
            if row not in dead:
                out[key] = row
        for key, row in self._pending_vector_rows:
            if row not in dead:
                out[key] = row
        self._vector_live = out
        return out

    def _committed_vector_live_rows(self) -> dict:
        """**提交点口径**的活向量行：`EntityKey → 行号`（不含本批）。

        只读 `vectors.ids` 的已提交段与 `vector_dead.log` 的已提交段。与 `vector_live_rows()`（已提交 + 本批，写路径与 `get_vector` 用它）是**两套口径**，各自有主：本函数服务 `read_committed()` 的向量视图，那一套**保持现状**。**不许**在这里「顺手并上本批的增量表」：那样事务中途的默认读又会看见本批。
        """
        dead = {record.row for record in self.vector_dead_records()}
        live: dict = {}
        for row, key in enumerate(self._committed_vector_ids()):
            if row not in dead:
                live[key] = row
        return live

    @property
    def vector_rows(self) -> int:
        """向量投影里**总行数**（含死行）。与 `vector_live_rows()` 的差就是这个库「换过几条向量」——一个每次写都追加、从不记死行的实现会让它只涨不落。口径同样是**已提交的 + 本批已追加的**。"""
        # **不物化 `_all_vector_ids()`**：那个要把整份身份表复制一遍（大库 82,719 条 ⇒ 0.59 s），而这里只要「几行」。
        # 两个加数就是 `_all_vector_ids()` 的两段（已提交 + 本批），逐字同源，所以**数与逐条列出来的行数恒等**。
        return len(self._committed_vector_ids()) + len(self._pending_vector_rows)

    def _has_vector(self, key) -> bool:
        """这条实体在**向量投影**里有没有一行。它问的是「向量投影里有没有这一行」，所以不可向量化的 kind 的答案是**否**，而不是报错——报错的是 `get_vector`。"""
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"_has_vector 的 key 必须是 EntityKey，收到 {type(key).__name__}：{key!r}")
        return key in self.vector_live_rows()

    def get_vector(self, key) -> list | None:
        """取一条向量；没有这一行 ⇒ `None`（不是空列表，两者必须分得开）。

        ## 与 `read_at(seq).get_vector()` 的**不对称**（如实登记）

        同一个坏库（提交点缺 `vector_dim`，而 `vectors.ids` 有身份记录）：**本口 ⇒ `None`**（`dim is None` 在取数之前就返回了）；**`read_at(seq).get_vector()` ⇒ `Corrupt`**（视图要读**历史**，元数据坏了不能编造一条「那一版没有向量」的答案）。

        **两个行为都保留**，不统一：本口是**热点路径**，`None` 的语义是「这个身份没有向量」，把它改成 `Corrupt` 会让「库还没写过向量 / 这条实体没有向量」这两种**正常**状态变成异常。视图那边冷、而且回答的是历史，错答案的代价更高，所以元数据坏了只能拒绝。
        """
        key = _require_entity_key(key, where="get_vector")
        if not key.has_vector:
            raise ValueError(
                f"{key.kind} 不可向量化（`identity.VECTORIZABLE`）——它没有向量可取")
        row = self.vector_live_rows().get(key)
        if row is None or self._current_dim() is None:
            return None
        return self._vector_at_row(row)

    def _vector_at_row(self, row: int) -> list:
        """按**行号**读一条向量（`get_vector` 与 `read_at` 的视图共用这一份取数）。

        `dim` 从**当前**向量空间取：维度由第一条向量定、之后不许变（写路径的 `_check_vector_dim` 就在挡），所以「现在这个 dim」就是历史每一行的 dim。
        """
        dim = self._current_dim()
        if dim is None:
            # **`Corrupt` 而不是 `ValueError`**：同一文件里「元数据坏了」（提交点缺 `vector_dim` 却有向量身份记录）都报 `Corrupt`；
            # `ValueError` 是参数错误的语义，会让「该重建的库」看起来像「调用方式不对」。
            raise Corrupt(
                f"CORRUPT：这个库的提交点里没有 vector_dim，却要读第 {row} 行向量——"
                f"有身份记录却没有维度，两份投影对不上（{VECTOR_FILE} / {COMMIT_MANIFEST}）")
        # **复用文件句柄**：这是**单条读**的路（`get_vector`、批量路径的退路、视图取一条），每次 `open()`
        # 的代价比真正要读的那 `dim*4` 字节还大。整批打分不走这里（`_score_pairs` 用 memmap 一块一块读）。
        # 句柄与缓存同生共死：`_forget_read_caches()` 之外，`close()` 里也关掉。
        path = self.path / VECTOR_FILE
        with self._vector_handle(path) as handle:
            handle.seek(row * dim * 4)
            raw = handle.read(dim * 4)
        if len(raw) != dim * 4:
            raise ValueError(
                f"{VECTOR_FILE} 的第 {row} 行只读到 {len(raw)} 字节，应该读到 {dim * 4}——"
                f"文件被截短了（{path}）")
        return list(_vec_of(dim).unpack(raw))

    def _vector_handle(self, path):
        """向量文件的**常驻读句柄**（惰性打开）。

        为什么要它：**单条读**（`get_vector`、批量路径的退路、视图取一条）每次 `open()`/`close()` 比读那 `dim*4` 字节还贵。**只在读路径上用**；写路径仍走 `_append_bytes`（它要 `ab` 语义与 fsync）。整批打分不经过这里（`_score_pairs` 用 `np.memmap` 分块读）。用 `contextlib.nullcontext` 包一层，是为了让调用点仍然写成 `with`（句柄由本对象持有，**不在这里关**）。
        """
        if self._vector_fh is None or self._vector_fh.closed:
            self._vector_fh = open(path, "rb", buffering=0)
        return contextlib.nullcontext(self._vector_fh)

    def _append_vector(self, key: EntityKey, values: list) -> None:
        """把向量写进向量投影：**追加一行**，并把这一条**原来那一行**记成死行。

        追加而不是就地覆盖，是崩溃语义决定的：就地覆盖会让「新向量 + 旧行」在崩掉之后同时可见（向量变了、行还是旧的），而那种不一致**在键级别看不出来**。追加则两件事都在同一次提交里换上去：崩在提交前 ⇒ 旧向量配旧行，一致。

        `live` 必须在**追加之前**读，而且它必须看得见**本批已经追加的那些行**：看不见的话，同一身份在一批里写两次时第二次的 `old` 是 `None` ⇒ 不记死第一次那一行 ⇒ 提交后两行活行。
        """
        dim = self._current_dim()
        if self._pending_seq is None:
            raise RuntimeError(
                "写向量行时没有在飞的事务——`born_seq` 是**必有**键（spec-1 §4.2），"
                "而没有提交号就写不出它；写 null 会让这个库下次打开时被拒绝，"
                "所以在这里当场报错（这是写路径的 bug，不是调用方的输入问题）")
        live = self.vector_live_rows()            # **追加之前**读：那才是"原来那一行"
        if dim is None:
            dim = len(values)
            self._pending_dim = dim
        #: 这一行**在盘上的行号**（= 已提交的行数 + 本批已追加的行数）。先算再写：写完之后 `vectors.ids` 就多了一行，
        #: 而那个数要的是「它前面有几行」。读 **records** 而不是 `_committed_vector_ids()`：后者是派生出来的 `EntityKey` 列表
        #: （每次调用 O(n)），而行号只要行数 ⇒ 直接取缓存长度，装载路径仍是 O(N) 而不是 O(N²)。
        row = len(self._committed_vector_records()) + len(self._pending_vector_rows)
        self._append_bytes(VECTOR_FILE, _vec_of(dim).pack(*values))
        self._append_bytes(
            VECTOR_IDS,
            (json.dumps({"kind": key.kind, "src_id": key.src_id,
                         "born_seq": self._pending_seq}, ensure_ascii=False) + "\n"
             ).encode("utf-8"))
        self._pending_vector_rows.append((key, row))
        old = live.get(key)
        if old is not None:
            self._kill_vector_row(old, self._born_seq_of_vector_row(old))
        # **增量维护缓存**——原来这里是 `self._vector_live = None`。丢掉它的后果：下一次 `_append_vector` 又要**重建整张表**
        # （O(活向量数)）⇒ 装载路径回到 **O(N²)**（实测每条耗时：N=250 → 52.4 ms；N=1000 → 71.6；N=2000 → **75.2**，随 N 涨）。
        # 就地改是**对的**：`live` 就是缓存本身，而「新行号覆盖旧行号」与「重建一遍」逐条相同（旧行号已经进了 `_pending_dead`）。
        if self._vector_live is not None:
            self._vector_live[key] = row

    # ------------------------------------------------------------ 节点映射段（spec §5.3.1）

    def node_of(self, key) -> int | None:
        """这个身份的整数节点号；没出现过（或还没提交）⇒ `None`。"""
        if key is None:
            raise ValueError("node_of 的 key 不能是 None")
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"node_of 的 key 必须是 EntityKey，收到 {type(key).__name__}：{key!r}")
        return self._node_map().forward.get(key)

    def key_of(self, node) -> EntityKey:
        """节点号 → 身份。**反向也要有**：没有它，从图查询拿到的结果回不到关系/向量两侧，那个结果就只是一串整数。"""
        if node is None:
            raise ValueError("key_of 的节点号不能是 None")
        if isinstance(node, bool) or not isinstance(node, int):
            raise ValueError(
                f"key_of 的节点号必须是整数，收到 {type(node).__name__}：{node!r}")
        reverse = self._node_map().reverse
        if node not in reverse:
            raise ValueError(
                f"节点号 {node} 不在 {NODE_FILE} 里——它不是一个身份（查不到的节点号"
                f"不该被当成一条实体）")
        return reverse[node]

    @property
    def nodes_next(self) -> int:
        """下一个要分配的节点号（从 0 递增，**分配后永不改变**，spec §5.3.1）。"""
        return self._pending_nodes if self._pending_nodes is not None else self._committed.nodes_next

    def node_count(self) -> int:
        """映射段里的节点数（读数）。"""
        return len(self._node_map().forward)

    def _node_for(self, key: EntityKey) -> int:
        """这个身份的节点号，**首次出现时分配**（与边记录在同一次提交里换上去）。

        **先查增量表**：`node_of` 读的是「**已提交**」的那一份，而本批刚分配的那些号还没提交 ⇒ 只看缓存会给同一个身份分配**第二个**号，而**节点号是身份、重复即损坏**。所以这一步不是优化，是正确性的必要条件。增量表**只服务分配**：`node_of` 的口径「还没提交 ⇒ None」一个字没变。
        """
        existing = self._pending_node_keys.get(key)
        if existing is None:
            existing = self.node_of(key)
        if existing is not None:
            return existing
        node = self.nodes_next
        self._append_bytes(
            NODE_FILE,
            (json.dumps({"node": node, "kind": key.kind, "src_id": key.src_id},
                        ensure_ascii=False) + "\n").encode("utf-8"))
        self._pending_nodes = node + 1
        self._pending_node_keys[key] = node
        return node

    def _node_map(self) -> "_NodeMap":
        """读 `nodes.map` 并建正反两张表，顺带把**形状上的问题**记下来。

        问题**不在这里抛**：`verify()` 的用处就是把状态**报出来**，而「同一行有两个节点号」恰恰是它该报的一种。抛出去的话，一个坏映射会让整个库打不开，而它本来只该让那一条实体被点名。

        读的是**提交点那一段**：本批刚分配、还没提交的那些行由 `_pending_node_keys` 提供，而它们**只服务分配**——这张表是「已提交的事实」。

        ## 提交成功之后**不整份重读**（`docs/18` §11.3）

        本笔新分配的那些行由 `_restore_read_caches_after_commit()` **就地**补进两张 dict：`_NodeMap` 是
        frozen dataclass，但里面两张 dict 是可变的（不做整表拷贝——拷贝是 O(N)，与整份重建同一量级）。
        能这么补的前提由 `_read_caches_can_patch()` 逐条判死：号必须正好是
        `range(old_nodes_next, new_nodes_next)`、身份与号都不能在旧表里出现过。判不了就整份重建，
        而 `problems` 只在重建那一支里产生（我们自己写下的新行形状恒定合法）。
        """
        if self._nodes is None:
            path = self.path / NODE_FILE
            forward: dict[EntityKey, int] = {}
            reverse: dict[int, EntityKey] = {}
            problems: list[str] = []
            if path.is_file():
                lines = self._committed_lines(path)
                # **整段一次解析**（大库 101,990 行实测：逐行 `json.loads` 153 ms → 整段 64 ms）。
                # 整段失败（有坏行、或夹着空行）就退回逐行——那一支与改动前逐字相同，坏行的
                # 「第 N 行不是合法 JSON：…」措辞一个字不变（`problems` 的顺序也相同）。
                bulk: list | None = None
                # 与 `_check_vector_ids()` 同一道预判：每行都应当是 `{` 开头的 JSON 对象。有一行
                # 不是（坏行 / 空行 / 别的值）就只走逐行——整段解析会在坏行之前的半个文件上白花
                # 时间，而两种走法给出的 `problems` 逐条相同（顺序也一样）。
                if lines and all(line.startswith("{") for line in lines):
                    try:
                        bulk = fastjson.loads("[" + ",".join(lines) + "]")
                    except (json.JSONDecodeError, ValueError):
                        bulk = None
                if bulk is not None:
                    source = enumerate(bulk, 1)
                else:
                    parsed: list[tuple[int, dict]] = []
                    for line_no, line in enumerate(lines, 1):
                        if not line.strip():
                            continue
                        try:
                            item = json.loads(line)
                        except json.JSONDecodeError as exc:
                            problems.append(f"{path.name} 第 {line_no} 行不是合法 JSON：{exc}")
                            continue
                        parsed.append((line_no, item))
                    source = parsed
                for line_no, item in source:
                    if (not isinstance(item, dict) or "node" not in item
                            or "kind" not in item or "src_id" not in item):
                        problems.append(
                            f"{path.name} 第 {line_no} 行不是一个节点映射"
                            f"（要有 node / kind / src_id）：{lines[line_no - 1]!r}")
                        continue
                    try:
                        node = item["node"]
                        # 快路径不构造那句 `where`：合法形态直接过，不合法时仍交给 `_check_count()`
                        # （`bool` 也在那里被单独挡下），报错措辞逐字不变。
                        if type(node) is not int or node < 0:
                            node = _check_count(
                                node, where=f"{path.name} 第 {line_no} 行的 node")
                        key = EntityKey(item["kind"], item["src_id"])
                    except ValueError as exc:
                        problems.append(f"{path.name} 第 {line_no} 行：{exc}")
                        continue
                    if node in reverse:
                        problems.append(
                            f"节点号 {node} 出现了两次（{reverse[node].kind}:"
                            f"{reverse[node].src_id} 与 {key.kind}:{key.src_id}）——"
                            f"节点号是身份，不是计数器")
                    if key in forward and forward[key] != node:
                        problems.append(
                            f"{key.kind}:{key.src_id} 有两个节点号（{forward[key]} 与 {node}）——"
                            f"分配后永不变（spec §5.3.1）")
                    forward.setdefault(key, node)
                    reverse.setdefault(node, key)
            self._nodes = _NodeMap(forward=forward, reverse=reverse, problems=tuple(problems))
        return self._nodes

    # ------------------------------------------------------------ 图侧的读写（本库自己的边段）

    def _edge_kind(self, relation) -> int:
        """关系名 → 边记录里的 `kind`。**没注册当场报错**（不兜底成 0）。"""
        if relation is None:
            raise ValueError(
                f"关系名不能是 None；已注册：{', '.join(sorted(EDGE_KINDS))}")
        if not isinstance(relation, str) or not relation:
            raise ValueError(
                f"关系名必须是非空字符串，收到 {type(relation).__name__}：{relation!r}")
        if relation not in EDGE_KINDS:
            raise ValueError(
                f"没注册的关系：{relation!r}；已注册：{', '.join(sorted(EDGE_KINDS))}——"
                f"注册表在 `multimodel.EDGE_KINDS`；静默给个 0 会让两种关系在盘上"
                f"长得一模一样")
        return EDGE_KINDS[relation]

    def _edge_segment(self, relation: str, *, create: bool):
        """本库这一段图的边段（关系名 → `<关系名>.edges`）。**不给 create 就不建文件**。"""
        segment = self._graph_segs.get(relation)
        if segment is not None:
            return segment
        path = self.path / f"{relation}{EDGE_SUFFIX}"
        if not path.exists() and not create:
            return None
        segment = GraphSegment(path, create=not path.exists())
        self._graph_segs[relation] = segment
        return segment

    def edge_relations(self) -> tuple[str, ...]:
        """**盘上有边段的那些关系**（按名字排序）。封存时要知道「该封哪些」。

        「装载完成 ⇒ 封存」的落点要问两个事实：关系注册表里有哪些关系（`EDGE_KINDS`）与哪些关系已经有边段（盘上那个文件在不在）。没有这个口，调用方只有两条路，两条都坏：**自己拼 `<关系名>` + 边段后缀**（把后缀的知识**抄第二份**，两处各拼一次迟早分叉）；或者**遍历 `EDGE_KINDS` 全体去 `seal_graph`**（它用的 `_edge_segment(…, create=True)` 会**真的建出**一段空边段 + 两份空 CSR ⇒ 装载器发明了库里没有的东西）。

        口径：**只报盘上有 `<关系名>.edges` 的**——「注册过但还没有边」不是这种关系（它的 CSR 没有可封存的事实来源）。
        """
        return tuple(sorted(relation for relation in EDGE_KINDS
                            if self._edge_segment(relation, create=False) is not None))

    def edge_count(self, relation: str = "follow") -> int:
        """这个关系的边记录数（**从边段文件算**，不是内存里的计数——Task 6 的判据）。"""
        self._edge_kind(relation)
        segment = self._edge_segment(relation, create=False)
        # 报**活边** ✓：它是面向用户的读数（装载器的判据 1 用它 ✓）。
        # 今天没有死边 ⇒ 与 `edge_count` 相同 ✓，行为一个字不变 ✓。
        return segment.live_edge_count if segment is not None else 0

    def out_neighbors(self, node, *, relation: str = "follow") -> list:
        """这个用户**关注**的那些用户（spec §5.3 的出邻接）。

        返回 `EntityKey`：跨模型说话一律用它，i64 的节点号只活在图模型内部。入参两种都收（`EntityKey` 或 `user_id` 字符串）。查不到节点号 ⇒ **空列表**（这个用户没有任何边），不是报错：没有边与「没查过」在邻接这件事上是同一个答案。
        """
        return self._neighbors(node, "out", relation)

    def in_neighbors(self, node, *, relation: str = "follow") -> list:
        """谁**关注**这个用户（入邻接）。与出邻接是**同一条记录的两个方向**。"""
        return self._neighbors(node, "in", relation)

    def _neighbors(self, node, direction: str, relation: str) -> list:
        self._edge_kind(relation)
        key = _as_user_key(node, where="邻居查询的用户")
        here = self.node_of(key)
        segment = self._edge_segment(relation, create=False)
        if here is None or segment is None:
            return []
        found = (segment.out_neighbors(here) if direction == "out"
                 else segment.in_neighbors(here))
        return [self.key_of(other) for other in found]

    # ------------------------------------------------------------ 多跳遍历（子项目 0.5）

    def _walk_neighbors(self, node, direction: str, relation: str) -> list:
        """按方向取一跳邻居：`out` / `in` / `both`。**别的取值当场报错**（不兜底成 out）。`both` 是「无向」：出边与入边各取一遍，按「出边序 + 入边序」去重——顺序确定，于是同一个图两次调用给同一份分层。"""
        if direction == "out":
            return self.out_neighbors(node, relation=relation)
        if direction == "in":
            return self.in_neighbors(node, relation=relation)
        if direction == "both":
            found, seen = [], set()
            for neighbour in (self.out_neighbors(node, relation=relation)
                              + self.in_neighbors(node, relation=relation)):
                if neighbour in seen:
                    continue
                seen.add(neighbour)
                found.append(neighbour)
            return found
        raise ValueError(
            f"未知的遍历方向 direction={direction!r}（可选 out / in / both）")

    def graph_layers(self, start, *, hops: int, direction: str = "out",
                     relation: str = "follow") -> dict[int, list]:
        """从 `start` 出发，返回**按最短距离分层**的节点：`{0: [start], 1: [...], …}`。

        ## 口径：最短距离恰好 k

        每一层只装「到这一跳才**第一次**到达」的节点（最短距离 = 层号），所以一个节点**至多出现在一层里**。**不是**「恰好 k 步可达」：那个量会把同一节点在多跳里各数一次（`A→B`、`A→C→B` 时 B 既在第 1 层又「两跳可达」），真数据上两者差 1,145 个节点。`seen` 集合就是这条口径的载体。

        ## 实现不复用 `graph/traverse.py`

        那个模块绑的是退役的 doc 侧引擎（节点是 `int`）；这里节点是 `EntityKey`、边在本库自己的边段里。**继承语义，不复用实现。**

        `hops` 必须是 ≥0 的整数（`bool` / 非整数 / 负数当场报错）；上限 6 是**命令层**的契约（防爆），不在这里写死。
        """
        hops = _hybrid_int(hops, where="hops", minimum=0)
        self._edge_kind(relation)          # 关系没注册 ⇒ 当场报错（不兜底）
        key = _as_user_key(start, where="遍历的起点")
        levels: dict[int, list] = {0: [key]}
        seen = {key}
        frontier = [key]
        for hop in range(1, hops + 1):
            discovered: list = []
            for node in frontier:
                for neighbour in self._walk_neighbors(node, direction, relation):
                    if neighbour in seen:
                        continue
                    seen.add(neighbour)
                    discovered.append(neighbour)
            levels[hop] = discovered
            frontier = discovered
        return levels

    def shortest_path(self, source, target, *, max_depth: int, direction: str = "out",
                      relation: str = "follow") -> list | None:
        """BFS 最短路（按跳数）。不可达 ⇒ `None`（**不是抛异常**：调用方要能区分「没有路」与「出错了」）。

        `max_depth` 是**允许的最大跳数**：`0` 时只有 `source == target` 才有路。同长度多解取**先被发现**的那条（发现顺序 = 边序，确定）——只给一条是刻意的：列出全部等长解会让人以为「都是最优」。
        """
        max_depth = _hybrid_int(max_depth, where="max_depth", minimum=0)
        self._edge_kind(relation)
        start = _as_user_key(source, where="最短路的起点")
        goal = _as_user_key(target, where="最短路的终点")
        if start == goal:
            return [start]
        previous: dict = {}
        seen = {start}
        queue = deque([(start, 0)])
        while queue:
            node, distance = queue.popleft()
            if distance >= max_depth:
                continue
            for neighbour in self._walk_neighbors(node, direction, relation):
                if neighbour in seen:
                    continue
                seen.add(neighbour)
                previous[neighbour] = node
                if neighbour == goal:
                    path = [goal]
                    while path[-1] != start:
                        path.append(previous[path[-1]])
                    path.reverse()
                    return path
                queue.append((neighbour, distance + 1))
        return None

    # ------------------------------------------------------------ 多模型查询（Task 13）

    def _followee_keys(self, follower) -> tuple | None:
        """关注集合（`EntityKey` 元组）；`follower=None` ⇒ `None`。

        **`None` 与空集是两件事**，混起来会安静地把查询改掉：空集是「我关注的人里没有谁写过回答」（结果是空的），`None` 是「这条查询根本没有关注条件」。把后者读成前者，`follower=None` 那条判据就会变成「筛成空」，而它与「筛对了」在读数上分不开。入参交给 `out_neighbors` 归一：校验与报错都不在这里重写一遍。
        """
        if follower is None:
            return None
        return tuple(self.out_neighbors(follower))

    def _query_vector(self, text, vector) -> list:
        """`text` / `vector` 二选一 → 一个查询向量（维度与这个库的向量空间对上）。

        `text` 要 `embedding=`。**不在这一层猜一个模型**：换一个模型就是换一个向量空间，分数会全变而不报错。
        """
        if text is None and vector is None:
            raise ValueError(
                "text 与 vector 必须给一个（一个向量查询要有一个方向）：两个都没给")
        if text is not None and vector is not None:
            raise ValueError(
                f"text 与 vector 只能给一个：两个都给时『用哪个』是猜的"
                f"（text={text!r}、vector={vector!r}）")
        dim = self._current_dim()
        if dim is None:
            raise ValueError(
                f"这个库还没有向量投影（{VECTOR_FILE} 里一条向量都没有）：多模型查询"
                f"要对候选打分，没有向量就没有分可打——先 `put(key, row=…, vector=…)`")
        if vector is not None:
            out = _check_vector(vector, where="查询向量")
        else:
            model = self.embedding
            if model is None:
                raise ValueError(
                    "传了 text= 而这次打开库时没有给 embedding=：`MultiModelStore` 不猜"
                    "嵌入模型（换一个模型就换一个向量空间）——要么建库时给 embedding=，"
                    "要么直接把算好的向量用 vector= 传进来")
            if not isinstance(text, str) or not text:
                raise ValueError(
                    f"text 必须是非空字符串，收到 {type(text).__name__}：{text!r}")
            # **查询文本必须走查询侧**（`embed_query`）：非对称模型（BGE 系）只在查询侧加指令前缀，文档侧加了反而掉分。
            # 之前这里用 `model.embed(...)`（文档侧）⇒ 实测同一库同一 k：两侧余弦 0.88、top-10 有 3 条不同、第 1 名
            # 0.4728 vs 0.4230 —— 跑的不是文档说要在跑的那个东西。
            out = [float(component) for component in embed_queries(model, [text])[0]]
        if len(out) != dim:
            raise ValueError(
                f"查询向量有 {len(out)} 维，而这个库的向量空间是 {dim} 维（第一条向量定的，"
                f"spec §5.1）——两套维度算出来的分是错的而不报错")
        if not any(component != 0.0 for component in out):
            raise ValueError(
                f"查询向量是**零向量**：它没有方向，余弦相似度无定义（与"
                f"`storage/vector_index` 拒收零向量是同一条裁定）——静默按 0 分处理会让"
                f"它看起来像『与所有东西都不像』")
        return out

    def _relational_candidates(self, followees, min_voteup: int) -> tuple[list, int]:
        """关系侧的候选：`voteup_count > min_voteup` **且**作者 ∈ `followees`。

        `followees=None` ⇒ 只按赞同数筛（没有图那一维）。返回 `([(身份, 行), …], 取数)`。取数走 `executor.execute`（**不是**在这一层自己拼谓词判定）：「走索引还是全表扫」由规划器定，取数路径只该有一处；选择性接的是按列统计。
        """
        from sentidb.relational import executor    # 局部 import：同 `column_statistics`
        node = Compare(f"{HYBRID_KIND}.voteup_count", ">", min_voteup)
        if followees is not None:
            node = And((node, InSet(f"{HYBRID_KIND}.author_id",
                                    tuple(sorted(key.src_id for key in followees)), False)))
        stats = self.column_statistics()
        before = self.row_reads
        rows = executor.execute(self, node, table=HYBRID_KIND,
                               selectivity=stats.selectivity_of(
                                   HYBRID_KIND, "voteup_count", ">", min_voteup))
        return ([(EntityKey(HYBRID_KIND, row[PK_COLUMN]), row) for row in rows],
                self.row_reads - before)

    def _graph_candidates(self, followees, min_voteup: int) -> tuple[list, int]:
        """图先的候选：逐个关注对象扫**他自己那一段作者区间**，再按赞同数筛。

        为什么不用 `executor.execute(Compare('answer.author_id', '=', …))`：`author_id` 是**文本**，而执行器的区间端点只做非负整数（文本没有「后继」）——那条路会退回全表扫，于是「图先」与「关系先」读的是同一批行，三种顺序的读数就分不开了。

        存储层的 `scan_index` 收**显式端点**，而 `author + "\\x00"` 恰好是这个序里 `author` 的直接后继：索引键是 `(kind, 保序值, src_id)` 的元组，`(kind, author) <= (kind, author, src_id) < (kind, author + "\\x00")` 对所有以 `author` 为值的行成立，而比 `author` 大的字符串都排在它之后——所以这个半开区间**恰好**是「这一个作者的全部回答」。
        """
        picked = []
        before = self.row_reads
        for key in followees:
            author = key.src_id
            for _found, row in self.scan_index(HYBRID_KIND, "author_id",
                                               author, author + "\x00"):
                voteup = row.get("voteup_count")
                if voteup is not None and voteup > min_voteup:
                    picked.append((EntityKey(HYBRID_KIND, row[PK_COLUMN]), row))
        return picked, self.row_reads - before

    def _score_pairs(self, query, pairs) -> list:
        """给一批 `(身份, 向量行号)` 打分：返回 `[(分数, 下标), …]`（下标指向 `pairs`），**已按 `(-score, key)` 排好**。

        ## 为什么要有这一处

        `_score` / `_vector_first` / `vector_top_k` 三条路都在做同一件事，而它们的候选集合、跳过规则与
        名次**必须逐条相同**——不然「三种顺序结果相同」只在当前这份数据上碰巧成立。所以分数口径与名次都
        只写在这里一处，三个调用点各自只负责「候选是谁」；三处各写一遍排序，迟早会排出不同的顺序。

        ## 怎么算

        `vectors.seg` 是定长 `dim×4` 的 float32，整份文件就是一张 `(行数, dim)` 的表：用
        `np.memmap(mode="r")` **只读**打开，按 2 万行一块走。块里的活行读进来是**单精度**
        （20000×512×4 ≈ 41 MB），点积与平方和按 32 列一片升到 float64 **累加**（中间块 ≈ 5 MB）。
        **不整份复制成 float64**：8 万行 × 512 维 × 8 B = 339 MB，那会把「按块」这件事做废。
        公式与 `_cosine` 同形：`dot / sqrt(ln * rn)`，最后夹到 `[-1, 1]`；只有求和顺序不同
        （分列累加 vs 逐元素顺序加），分数在小数点后约 15 位有差，打印到 4 位小数不可见。

        ## 零向量**跳过**（不是按 0 分）

        `_cosine` 对零向量当场报错；这里在算分之前用「平方和 == 0」把它判出来、**不进结果**。跳过与
        `_cosine` 的裁定是同一条：零向量没有方向，余弦无定义——按 0 分处理会让它看起来「与所有东西都
        不像」，而那是一个结论，不是事实（事实是这个数算不出来）。

        **非有限分量（NaN / inf）不跳过**：那种向量的余弦在 `_cosine` 里算成 NaN，而 Python 的
        `max(-1.0, min(1.0, nan))` 是 `1.0`（nan 的比较恒 False）。跳过它会把 `total` 改小，所以批量
        内核按同一个夹法把它记成 1.0——只为「读数不变」，不是在给 NaN 找语义。

        **查询向量自己是零向量**不在这里管：`_query_vector` 会当场报错。万一有人绕过它直接调
        `_score`，批量点积的分母会是 0 ⇒ 这里退回逐条路径，让 `_cosine` 照旧抛原来那句。

        ## 名次：`(-score, key)`，一个键都不改

        降序分数用 `argsort(-score)` 取，**同分**的段再按 `EntityKey` 升序排一遍——两半合起来就是原来那一行
        `sort(key=lambda item: (-item[0], item[1]))` 的全序。同分的段通常不存在（大库实测 0 段），所以
        这一段只在真有并列时才花钱；按键排序只在段内做，不把 8 万个键都拿去做全序比较。

        ## 错误路径**不退化**

        行号越界 / `vectors.seg` 被截短 ⇒ 交给 `_vector_at_row(row)` 抛原来那句（「第 N 行只读到 X
        字节」）——批量路径不许把坏库读成「少几条结果」。`dim is None`（提交点缺 `vector_dim`）⇒ 与
        `get_vector` 同一个口径：取不到向量 ⇒ 一条都不打分（`Corrupt` 那条裁定只在**按行读**的口上，
        见 `_vector_at_row`）。memmap 建不出来（空文件、权限、文件被锁、numpy 不在）⇒ 退回逐条路径，
        答案逐条相同，只是慢。
        """
        if not pairs:
            return []
        dim = self._current_dim()
        if dim is None:
            # 与 `get_vector` 同一个口径：没有维度 ⇒ 每条都「取不到向量」⇒ 一条都不打分（跳过，不抛）。
            return []
        try:
            import numpy as np
        except ImportError:                       # numpy 是运行依赖（`pyproject.toml`）；万一不在就退回逐条
            return self._score_pairs_serial(query, pairs)

        path = self.path / VECTOR_FILE
        try:
            size = path.stat().st_size
        except OSError:                           # 连大小都问不到 ⇒ 退路（由逐条路径抛出原来那句）
            return self._score_pairs_serial(query, pairs)
        row_bytes = dim * 4
        full_rows = size // row_bytes
        if full_rows == 0:
            # 空文件 / 不足一行：memmap 建不出来，而任何行号都该报「只读到 0 字节」——交给逐条路径。
            return self._score_pairs_serial(query, pairs)
        for _key, row in pairs:
            if not 0 <= row < full_rows:
                # 越界（截短 / 坏行号）：交给 `_vector_at_row` 抛原来那句「只读到 N 字节」。
                # 批量路径不许把坏库读成「少几条结果」。
                self._vector_at_row(row)
        chunk_rows = min(_VECTOR_SCORE_CHUNK,
                         max(1, _VECTOR_SCORE_CHUNK_BYTES // row_bytes))
        try:
            table = np.memmap(path, dtype="<f4", mode="r", shape=(full_rows, dim))
        except (OSError, ValueError):             # 空映射/权限/文件被锁 ⇒ 退路
            return self._score_pairs_serial(query, pairs)

        q = np.asarray(query, dtype=np.float64)
        q_norm_sq = float(np.dot(q, q))
        if q_norm_sq == 0.0:
            # 「查询向量自己是零向量 ⇒ 报错」这条裁定归 `_cosine`；批量内核算不出它（分母为 0），
            # 退回逐条让 `_cosine` 照旧当场报错，而不是算出一串 nan 分。
            return self._score_pairs_serial(query, pairs)
        count = len(pairs)
        indices = np.arange(count, dtype=np.int64)
        rows = np.fromiter((row for _key, row in pairs), dtype=np.int64, count=count)
        by_row = np.argsort(rows, kind="stable")
        rows, indices = rows[by_row], indices[by_row]
        #: `scoreable` 标记**真的打了分**的那些（零向量不算）：第三个数 `total` 就是它的和，
        #: 所以「跳过」必须显式记下来，而不是靠分数里留一个哨兵（分数本身可能是 NaN，见下）。
        scores = np.empty(count, dtype=np.float64)
        scoreable = np.zeros(count, dtype=bool)
        buffer = None
        pos = 0
        while pos < count:
            base = int(rows[pos])
            end = min(base + chunk_rows, full_rows)
            stop = int(np.searchsorted(rows, end, side="left"))
            chunk = rows[pos:stop]
            if (int(chunk[0]) == base and int(chunk[-1]) == end - 1
                    and len(chunk) == end - base):
                # 这一块全是活行（大库的常态）：直接用映射视图，连那 41 MB 的复制都省掉。
                block = table[base:end]
            else:
                # **只读块内的活行**：映射视图不复制，花式索引只把选中的那些行读成单精度块。
                block = table[base:end][chunk - base]
            height = len(chunk)
            if buffer is None or buffer.shape[0] != height:
                # 复用一块 float64 中间缓冲：80 次 astype 各自新分配会反复缺页，那比拷贝本身还贵。
                buffer = np.empty((height, _VECTOR_SCORE_COLS), dtype=np.float64)
            dots = np.zeros(height, dtype=np.float64)
            norm_sq = np.zeros(height, dtype=np.float64)
            for col in range(0, dim, _VECTOR_SCORE_COLS):
                width = min(_VECTOR_SCORE_COLS, dim - col)
                tile = buffer[:, :width]
                np.copyto(tile, block[:, col:col + width])
                # 点积与平方和都走 `einsum` 的 float64 累加：不经过 BLAS 的线程池（那玩意儿首次调用
                # 会一次性占掉几十 MB 的 worker 缓冲，而这里每块的中间块只有 5 MB）。
                dots += np.einsum("ij,j->i", tile, q[col:col + width])
                norm_sq += np.einsum("ij,ij->i", tile, tile)
            # 零向量**跳过**（不是按 0 分）：平方和恒为 0 时余弦无定义，`_cosine` 在这里会抛。
            ok = norm_sq != 0.0
            with np.errstate(invalid="ignore", over="ignore"):
                part = np.clip(dots[ok] / np.sqrt(q_norm_sq * norm_sq[ok]), -1.0, 1.0)
            # **NaN 分数照 `_cosine` 的夹法处理**：`max(-1.0, min(1.0, nan))` 在 Python 里是 1.0
            #（nan 的比较恒 False，两个 `min`/`max` 都保留第一个参数）。只有非有限分量才走得到这里，
            # 但跳过它就会改动 `total`——那正是「候选集合不变」不许发生的事。
            part[np.isnan(part)] = 1.0
            where = indices[pos:stop][ok]
            scores[where] = part
            scoreable[where] = True
            pos = stop
        # 名次：先按分数降序（同分的段不动），再把**同分**那些段按身份升序排一遍。
        keep = np.flatnonzero(scoreable)
        order = keep[np.argsort(-scores[keep], kind="stable")]
        ordered = scores[order]
        starts = np.concatenate(([0], np.flatnonzero(ordered[1:] != ordered[:-1]) + 1))
        lengths = np.diff(np.append(starts, len(order)))
        for start, length in zip(starts[lengths > 1].tolist(), lengths[lengths > 1].tolist()):
            group = order[start:start + length]
            order[start:start + length] = sorted(group.tolist(), key=lambda at: pairs[at][0])
        # `tolist()` 一次把整列转成 Python 数：逐项 `float()`/`int()` 在 8 万条上是 80 ms 的量级。
        return list(zip(scores[order].tolist(), order.tolist()))

    def _score_pairs_serial(self, query, pairs) -> list:
        """memmap 走不通时的退路：**逐条**读 + `_cosine`（与批量改造前同一条路，答案逐条相同）。

        为什么留着它：`vectors.seg` 读不了（空文件、权限、被别的进程锁住）时，查询不该从「慢」变成
        「报一个与数据无关的错」；而它也保证 `_cosine` 在退路上仍然是**一对向量**的唯一权威。
        返回的口径与批量路径**逐字一致**：零向量跳过、按 `(-score, key)` 排好。
        """
        out = []
        for index, (_key, row) in enumerate(pairs):
            values = self._vector_at_row(row)
            if not any(component != 0.0 for component in values):
                continue
            out.append((_cosine(query, values), index))
        out.sort(key=lambda item: (-item[0], pairs[item[1]][0]))
        return out

    def _score(self, candidates, query) -> list:
        """给候选打分，按**分数降序、同分按身份升序**排（顺序必须是确定的；名次由 `_score_pairs` 一处给出，与 `vector_first` / `vector_top_k` 共用同一个全序）。

        `candidates` 是 `[(身份, 行), …]`——行**跟着身份一起传进来**：这些行是取数那一步已经读到的，在这里再 `get_row` 一次会让「取数读数」多算一遍，读数就不再是这次查询的真实代价。

        ## 打不了分的候选**跳过**

        「打不了分」有两种，而它们是同一件事的两面：**取不到向量**（没有文本的实体**不欠**向量投影；「行是 `put_row` 写的、向量从没写过」也落在这一格里）、**向量全是 0**（没有方向 ⇒ 余弦无定义）。

        **一个无法打分的候选在相似度查询里不可能是答案**——所以跳过是**语义精确**的，不是「少返回几条」那种静默。三条路必须用**同一个口径**排除它：`vector_first` 从名次里往下走，本来就「走不到」没有向量的行；关系侧这两条路要在这里把它排掉，**三种顺序的结果才可能逐条相同**。

        这一格**取代**了原来的裁定（「候选缺向量 ⇒ 当场报错」）：旧裁定担心的是「少返回几条」与「库里就是这么多」分不开，而那个担心在**没有裁定①**的时候成立。裁定① 之后「没有向量」变成了一个**合法状态**，所以按实体判的那一半落在 `verify()`，而「能不能打分」这一半落在这里。

        **`_cosine` 一个字没改**：它仍然是一对向量的唯一权威（零向量当场报错；「查询向量自己是零向量」那条裁定也靠它）。这里只是把同一个公式批量化（`_score_pairs`）：取不到向量的候选在**进批量之前**就跳过，向量全是 0 的由批量内核判出来跳过。**别**把 `_cosine` 改成不抛——那会把裁定③一起做掉。
        """
        live = self.vector_live_rows()
        pairs, rows = [], []
        for key, row in candidates:
            vector_row = live.get(key)        # 与 `get_vector` 同一条查找：向量投影里没有这一行 ⇒ 打不了分
            if vector_row is None:
                continue
            pairs.append((key, vector_row))
            rows.append(row)                  # 关系侧那一行跟着身份一起传进来（不在这里再 `get_row`）
        scored = [(score, pairs[at][0], rows[at])
                  for score, at in self._score_pairs(query, pairs)]
        return scored

    def _vector_first(self, followees, min_voteup: int, k: int, query) -> tuple[list, int, int]:
        """向量先：给**全库活着的向量**打分，再按名次往下走，边走边查行筛。

        打分那一笔是**全库**（`n_live`）——这正是代价模型里 `BRUTE_MS_PER_VEC × n_live` 说的那件事。**「全库」是就「活着的向量行」而言**：一条**向量全是 0** 的行会被跳过，所以返回的第三个数是**真的打了几条分**——`work['vector_scored']` 报的是它，而不是 `n_live`。

        这一笔现在走 `_score_pairs`（memmap 分块 + float64 累加），不再是「逐条 seek + `_cosine`」；**候选集合、零向量跳过、排序键 `(-score, key)` 都没变**，变的只是分数怎么算出来的。

        ## 零向量**跳过**，不许抛

        「没有方向的向量」在相似度检索里**不可能是候选**——跳过是语义精确的。这同时是给**已经存在零向量的库**的出路：真库里有 23 条（旧装载器给空文本算出来的），只要有一条留在库里，**抛出去就等于「这个库查不动」**。

        **不抛 ≠ 把零向量按 0 分处理**：它连名次都不进（0 分会让它看起来「与所有东西都不像」，那是一个结论，而事实是这个数算不出来）。而**查询向量自己是零向量**照样当场报错——那一条在 `_query_vector` 里，与 `_cosine` 是同一条裁定。

        走的过程中每查一行算一次关系侧取数。**那一笔是「关系条件真的生效了」的读数**：一个把关系条件实现成「恒真」的实现只走前 k 名，一个完全不筛的实现走前 k 名且返回违反条件的行。
        """
        live = self.vector_live_rows()
        pairs = list(live.items())            # (身份, 行号)：行号就是打分要读的那一行
        scored = self._score_pairs(query, pairs)
        out, walked = [], 0
        for score, at in scored:
            key = pairs[at][0]
            if len(out) == k:
                break
            if key.kind != HYBRID_KIND:        # 别的 kind 不在这一问的范围里
                continue
            row = self.get_row(key)            # 一次 `_row_at`：算一次关系侧取数
            walked += 1
            if not row:
                continue
            if followees is not None:
                author = row.get("author_id")
                if author is None or EntityKey("user", author) not in followees:
                    continue
            voteup = row.get("voteup_count")
            if voteup is None or not voteup > min_voteup:
                continue
            out.append((score, key, row))
        return out, walked, len(scored)

    def vector_top_k(self, *, text=None, vector=None, kind: str | None = None,
                     k: int = 10, keys=None) -> tuple[list, int]:
        """**纯向量 top-k**：全库（或某个 kind 内）按相似度取前 k 条实体。

        ## 它与 `mm-query` / `mm-hybrid` 的分工

        那两条是**混合查询**：`FOLLOWING` 与 `SIMILAR` 都是必填。本口补的是另一个问法——「全库最像这句话的 N 条」——它**不需要任何图条件**。

        ## 候选从 `vector_live_rows()` 取（只返回活行）

        死行（被换掉的旧向量、被删实体的向量）不在那张表里 ⇒ 墓碑天然不出现。**不许**枚举 `vectors.ids` 再按行号读向量：那会把死行当活行。

        ## 打分与 `_vector_first` / `_score` 同一个内核

        三条路都走 `_score_pairs`：候选先按「能不能打分」筛一遍（取不到向量 / 向量全是 0 的候选**跳过**，不是按 0 分处理），再按 `(-score, key)` 排。批量点积的分块、float64 累加、零向量跳过都在那一处——命令层不许再写第二份余弦。

        ## `k=0` 与 `kind=None`

        `k=0` ⇒ `hits` 为空、`total` 照算（`-k 0` 是「只数不列」）。`kind=None` ⇒ **跨全部 kind**（排序在全部候选上做）；给了 `kind` ⇒ 先按 kind 筛、再排名（「在 answer 里最像的 10 条」，不是「全库前 10 条里的 answer」）。

        返回 `(hits, total)`：`hits = [(score, EntityKey, row), …]`（score 降序、同分按 `EntityKey` 升序），`total` 是**参与打分的候选数**。

        ## `keys`（`mm-vector --from`）

        `keys` 非 `None` 时**只在这些键里打分**（候选池 = 一批制品的行）。为什么加在库里而不是在命令层再写一遍余弦：打分 + 排序 + 「零向量跳过」那三条口径只该有一份实现。
        """
        query = self._query_vector(text, vector)
        k = _hybrid_int(k, where="k", minimum=0)
        kinds = self.kinds()
        if kind is not None and kind not in kinds:
            raise ValueError(
                f"这个库没有 `{kind}` 这一类（有的是：{' / '.join(kinds)}）")
        if keys is not None:
            keys = set(keys)
        live = self.vector_live_rows()
        pairs = []
        for key, row in live.items():
            if kind is not None and key.kind != kind:
                continue
            if keys is not None and key not in keys:
                continue
            pairs.append((key, row))          # 先按 kind / 候选池筛，**再**打分（裁掉的候选真的不算距离）
        scored = self._score_pairs(query, pairs)
        hits = []
        for score, at in scored:
            key = pairs[at][0]
            if len(hits) >= k:
                break
            row = self.get_row(key)            # 活行守卫：墓碑/已删实体不出现
            if not row:
                continue
            hits.append((score, key, row))
        return hits, len(scored)

    def _live_vectors(self) -> int:
        """向量投影里**活着**的行数（spec §7.3 的 `n_live`）。

        **不写「0 怎么办」那一条分支**：它走不到。`_query_vector` 在选路之前就要求这个库有向量空间，而非 None 的 `_current_dim()` 只可能来自「至少写过一条向量」——写了它就是一段谁都走不到的代码。
        """
        return len(self.vector_live_rows())

    def _choose(self, order: str, m_rows: int, n_live: int) -> "HybridPlan":
        """算两种代价，按 `order` 定下这一次走哪条路，并把**为什么**写成一句可核对的话。

        两个代价都来自 `optimizer/cost.py` 的常数（**同一处算术**）——在这一层再写一遍公式就有了第二份权威，而两份不一致时什么都不会报错。

        **`graph_first` 永远不会被 `auto` 选中**：模型的两个代价项说的都是「先取候选」的两条路，而 `graph_first` 与 `relational_first` 在**打分那一笔**上同价，打平按既有纪律取更确定的那条。它不是不许用，是要**显式要**。
        """
        from sentidb.optimizer import cost as optimizer_cost   # 局部 import：同 `column_statistics`
        costs = optimizer_cost.hybrid_score_costs(m_rows, n_live)
        if order == "auto":
            chosen = ("relational_first"
                      if costs["relational_ms"] <= costs["vector_ms"] else "vector_first")
        else:
            chosen = order
        reason = (
            f"关系先：给候选集 {m_rows} 行打分（pre 内核 "
            f"{optimizer_cost.PRE_MS_PER_VEC:.2e} ms/行） = {costs['relational_ms']:.3f} ms；"
            f"向量先：暴力扫全库 {n_live} 行（post 内核 "
            f"{optimizer_cost.BRUTE_MS_PER_VEC:.2e} ms/行） = {costs['vector_ms']:.3f} ms；"
            f"翻转点 m* = {costs['crossover_rows']:.0f} 行"
            f"（m ≤ m* ⇒ 关系先更便宜，spec §7.3）")
        if order == "auto":
            reason += f"。选{'关系先' if chosen == 'relational_first' else '向量先'}"
        else:
            reason += f"。order={order!r} 是调用方钉死的，两个代价只用来解释它贵不贵"
        return HybridPlan(order=chosen, requested_order=order, m_rows=m_rows, n_live=n_live,
                          relational_ms=costs["relational_ms"],
                          vector_ms=costs["vector_ms"],
                          crossover_rows=costs["crossover_rows"], reason=reason)

    def relational_part(self, *, follower, min_voteup: int = 100) -> list:
        """关系部分：图（关注）+ 范围（赞同数）筛出的回答，**按身份排序**。

        它是「关系条件真的生效了」的读数面——单独拿出来与 SQLite oracle 逐条对拍。返回 `EntityKey`。排序只为让读数确定：**结果的顺序由相似度定**，不由这里定。
        """
        followees = self._followee_keys(follower)
        candidates, _read = self._relational_candidates(
            followees, _hybrid_int(min_voteup, where="min_voteup", minimum=0))
        return sorted(key for key, _row in candidates)

    def explain(self, text=None, *, follower, min_voteup: int = 100, k: int = 10,
                order: str = "auto", vector=None) -> "HybridPlan":
        """算出这次查询的**计划**：`order` / 两种代价 / 候选数 `m` / 翻转点 `m*`。

        查询向量**不参与选路**（代价只取决于 `m` 与 `n_live`），但它照样被校验一遍：一份跑不起来的查询不该拿到一份「计划」。`k` 同理。

        **`m` 是数出来的，不是估的**：按列统计里没有「作者 ∈ 关注集合」这一维（采的是单列分布），所以 `m` 估不出来——spec §7.3 的 `m` 就是关系侧候选数。
        """
        min_voteup = _hybrid_int(min_voteup, where="min_voteup", minimum=0)
        _hybrid_int(k, where="k", minimum=1)
        order = _check_hybrid_order(order)
        self._query_vector(text, vector)
        followees = self._followee_keys(follower)
        candidates, _read = self._relational_candidates(followees, min_voteup)
        return self._choose(order, len(candidates), self._live_vectors())

    def hybrid(self, text=None, *, follower, min_voteup: int = 100, k: int = 10,
               order: str = "auto", vector=None) -> "HybridResult":
        """图 + 关系 + 向量**一次计划**（本方案的 showcase）：「我关注的人写的、赞同 > 100 的回答里，和这句话最像的 10 条」。

        ## 没有 `content_ids=` 参数——**这是判据的一部分**

        旧查询要调用方每次传「关系侧 content_id ↔ 向量侧 doc_id」的映射，那就是「同一件事两份机制」（一个桥要有人维护，而桥错了的表现是「结果对不上、全程不报错」）。这里三个投影同属一个库、同一个提交点——**没有桥要搭**。旧路径留在原处，不再接新查询。

        ## 三种顺序

        | order | 怎么走 | 读数上的特征 |
        |---|---|---|
        | `graph_first` | 遍历 follows 拿作者集合 → **按作者**取他们的回答 → 按赞同数筛 → 打分 | `relational_rows` 只有关注对象的回答 |
        | `relational_first` | 走 `voteup_count` 索引拿候选 → 用关注集合筛作者 → 打分 | `relational_rows` = 赞同数达标的**全部**回答 |
        | `vector_first` | 给全库向量打分 → 按名次往下走，边走边核关系条件 | `vector_scored` = 能打分的那些（零向量跳过） |
        | `auto` | 算两种代价，关系先更便宜就关系先，否则向量先 | 只在前两者之间选 |

        三种顺序**结果相同、读数不同**：只断「结果相同」对一个忽略 `order` 的实现恒真，只断「读数不同」对一个乱走但答案错的实现恒真——两条一起才说明「选了不同的路、走到同一个地方」。

        **「结果相同」有一条前提：三条路要用同一个口径排除掉「打不了分的候选」**：`vector_first` 从名次里往下走，打不了分的行它**根本走不到**；关系侧那两条路要显式跳过（`_score`）。不统一的话，「结果相同」只在当前这份数据上碰巧成立。

        ## `planning_rows` 为什么要单独报

        选路要用 `m`，而 `m` 只有**数出来**才有。那一次枚举**同时就是 `relational_first` 那条路的取数**，所以那条路复用它（`planning_rows` = 0），而另外两条路要再读一遍自己的。**同一条路的总取数是 `relational_rows + planning_rows`**，那个数在「调用方钉死 order」与「auto 选中同一条路」两种调法下**相同**。
        """
        min_voteup = _hybrid_int(min_voteup, where="min_voteup", minimum=0)
        k = _hybrid_int(k, where="k", minimum=1)
        order = _check_hybrid_order(order)
        query = self._query_vector(text, vector)
        followees = self._followee_keys(follower)
        if order == "graph_first" and followees is None:
            raise ValueError(
                "order='graph_first' 要先有一个关注对象：那条路的第一步就是遍历 follows。"
                "follower=None 时没有图可走——要「不筛作者」请用 'relational_first' 或 "
                "'vector_first'")
        n_live = self._live_vectors()
        graph_nodes = 0 if followees is None else 1 + len(followees)

        candidates, planning_rows = self._relational_candidates(followees, min_voteup)
        m_rows = len(candidates)
        plan = self._choose(order, m_rows, n_live)

        if plan.order == "relational_first":
            # 复用选路那一次枚举：**同一个候选集**，不重读一遍
            scored = self._score(candidates, query)
            work = {"graph_nodes": graph_nodes, "relational_rows": planning_rows,
                    "vector_scored": len(scored), "planning_rows": 0}
        elif plan.order == "graph_first":
            picked, read = self._graph_candidates(followees, min_voteup)
            scored = self._score(picked, query)
            work = {"graph_nodes": graph_nodes, "relational_rows": read,
                    "vector_scored": len(scored), "planning_rows": planning_rows}
        else:
            walked_out, walked, scored_n = self._vector_first(followees, min_voteup, k, query)
            scored = walked_out
            work = {"graph_nodes": graph_nodes, "relational_rows": walked,
                    "vector_scored": scored_n, "planning_rows": planning_rows}

        rows = [dict(row, score=score) for score, _key, row in scored[:k]]
        return HybridResult(rows, plan=plan, work=work, k=k)

    # ------------------------------------------------------------ I-MODEL 校验

    def attach_projection(self, projection) -> None:
        """把一个投影接进校验（向量、图…）。行投影是内置的，不用接。

        **接的时候就把线接对**：投影声明的 kind 必须与 `identity` 的注册表一致（一个「向量投影」却说它有 `user` 的向量，是接错线而不是数据问题），名字不能重复——重复的话 `verify()` 会在同一个名字上问两次，而两次答案不同时报告里只会出现一个名字。
        """
        _check_projection(projection)
        known = {p.name for p in self._projections}
        if projection.name in known or projection.name == ROW_PROJECTION:
            raise ValueError(
                f"投影名字 {projection.name!r} 已经接过了（现有："
                f"{', '.join(sorted(known | {ROW_PROJECTION}))}）——同一个名字不能接两次")
        for kind in sorted(projection.kinds()):
            resolved = _coerce_kind(kind)          # 不认识的 kind 当场报错
            expected = expected_projections(resolved)
            if projection.name not in expected:
                raise ValueError(
                    f"{resolved.value} 不该有 {projection.name!r} 投影——"
                    f"`identity` 说它该有的是：{', '.join(expected)}")
        self._projections.append(projection)

    def attach_graph_segment(self, segment, *, name: str | None = None) -> None:
        """把一个**图段**接进校验。图段与关系行是两套文件，接触点只有这一个显式入口——不接的话，`verify()` 不会去猜盘上哪个 `.edges` 属于这个库。"""
        if segment is None:
            raise ValueError(
                "接上来的图段不能是 None——`verify()` 会把它当成『图那一侧没有东西要验』")
        for attr in ("out_path", "in_path", "edge_count", "edge_records", "sealed", "has_csr"):
            if not hasattr(segment, attr):
                raise ValueError(
                    f"接上来的不是一个图段：它没有 {attr!r}（要 `GraphSegment`）")
        label = name if name is not None else Path(segment.path).name
        if not isinstance(label, str) or not label:
            raise ValueError(f"图段的名字必须是非空字符串，收到 {label!r}")
        self._graphs.append((label, segment))

    @property
    def projections(self) -> tuple[str, ...]:
        """现在能验哪些投影的名字（内置的行投影在最前面）。"""
        return tuple([ROW_PROJECTION] + [p.name for p in self._projections])

    def _sync_providers(self) -> None:
        """把**本库自己的**投影接进校验（向量 / 图），接过的就不重复接。

        它是「这个库现在有哪些投影」的唯一来源，也是 `unverified` 的语义所在：`create()` 之后一条向量都没有 ⇒ `unverified` 里有 `vector`；写过第一条向量之后它就从那里消失。**没接上却当「验过了」** 与 **接上了却还说「未验」** 两头都是错的，所以这件事只在一处做。
        """
        names = {p.name for p in self._projections}
        if self._committed.vector_dim is not None and VECTOR_PROJECTION not in names:
            self.attach_projection(VectorProjection(self))
        if self._graph_segs and GRAPH_PROJECTION not in names:
            self.attach_projection(GraphProjection(self))

    def _all_graphs(self) -> list:
        """要验的图段：调用方接上来的（`attach_graph_segment`）+ 本库自己的边段。"""
        return list(self._graphs) + sorted(self._graph_segs.items())

    def _edge_snapshot(self) -> dict:
        """本库边段的**边记录快照**：`{段名: [Edge, …]}`。

        `verify()` 里有两条读数要逐条看同一批边——图投影的键集与 `_edge_readings`。而 `edge_records()` 是
        **逐条从边段读**的（152,601 条边实测 2.2 s），读两遍就是把同一批字节解析两遍。这里只解析一次，
        两条读数各拿同一份：判据、次序、逐条点名都取自同一批记录，与各读一遍逐条相同。
        """
        return {name: segment.edge_records()
                for name, segment in self._graph_segs.items()}

    def verify(self, key: EntityKey | None = None) -> VerifyReport:
        """校验 I-MODEL（spec §6）。

        **必须能指出是哪一条实体、缺哪个投影**——只回答「不通过」的校验在批量装载里没有用。`key` 给了就只查那一条，不给就全库。

        键集合取的是**并集**（行投影 ∪ 每个接上来的投影）：交集会让「只在向量模型里存在的实体」整个消失，而那种缺口恰恰是这条不变量要抓的。

        一个库该验但今天没有投影可验的名字**不静默**：它们进 `unverified`，`fully_verified` 因此为假。`ok` 只管「验过的那些没有缺口」。

        **「该有哪些投影」按实体判，不按 kind 判**：一条**没有任何文本**的实体没有东西可向量化，它**不欠**向量投影——判据是它行里那一列（口径来自 `schema.json` 的 `vector_text`，见 `_nothing_to_vectorize`，那里写着三个**不敢放行**的分支）。这一格**不动 `unverified`**：后者问的是「这个 **kind** 有没有接上向量投影的提供者」，而裁定①问的是「**这一条**欠不欠」——两件事，改错了会当场少报一整类缺口。
        """
        self._require_schema()
        if key is not None and not isinstance(key, EntityKey):
            raise ValueError(
                f"verify 的 key 必须是 EntityKey（或 None = 全库），"
                f"收到 {type(key).__name__}：{key!r}")
        kinds = None if key is None else [key.kind]
        if key is None:
            # 全库校验可以切给子进程（`docs/19` 第 15 项）。**并行只是加速，不是判据**：
            # 切不动（有外接投影/写事务在飞/平台不支持）或任何一步出岔子都返回 `None`，
            # 下面这段串行实现**一行没动**、照旧跑完并给出同一份报告。
            parallel_report = self._verify_via_parallel()
            if parallel_report is not None:
                return parallel_report
        # 事实来源那一侧扫**一次**，顺手留下派生结构对拍要用的活行表（「索引指的这行还在吗」不必再读一遍盘）。
        # 见 `_live_rows_and_alive`——`live` 与 `alive` **同一遍扫描**。
        live, alive = self._live_rows_and_alive(kinds)
        # **图投影的键集只算一遍**：边段是逐条读盘的（`edge_records()`，真库 152,601 条边 1.5 s），而这一次
        # 校验要问两遍同一份键集（并集一遍、每个投影的成员集一遍，见下）。这里把每个投影的键集**算一次**、
        # 装进一个只读视图交给那两遍 ⇒ 两遍都是查表。判据仍然是各自那份 `keys()`（图投影走
        # `keys_over()`，同一份实现）；同名投影接不进来，所以不可能有两份不同的答案。
        # **这不是缓存**：这些集合只活在这一次 verify() 里，函数一返回就没有人拿着它们。
        edges = self._edge_snapshot()
        providers: list[Projection] = [
            _SnapshotProjection(
                projection.name, projection.kinds(),
                projection.keys_over(edges) if isinstance(projection, GraphProjection)
                else projection.keys())
            for projection in [RowProjection(live, tuple(self._columns))]
            + list(self._projections)]
        if key is not None and key.kind not in self._columns and not any(
                key.kind in p.kinds() for p in providers):
            self._columns_of(key.kind)             # 抛同一句"没有关系投影"的错
        gaps: list[Gap] = []
        hits = {p.name: 0 for p in providers}
        # **派生结构那一侧的快照**：每棵索引整棵扫一遍（`_index_snapshot`）。行段里一条活行都没有的 kind 不扫
        # ——`_derived_gaps` 对它一条都不问，而 `_index_readings` 会自己退回 `stats()` 读条目数。
        snapshot = self._index_snapshot({current.kind for current in live}, alive)
        # **每个投影的键集只建一次**。两个投影的 `contains` 原来每次调用都**重建整个集合** ⇒ 主循环
        # `len(keys) × len(providers)` 次全量重建 ⇒ **O(n²)**（11,525 个实体+边时 21 秒；73,028 个时 32 分钟还没完）。
        # **为什么可以这样替换**：两个投影的 `keys()` 与 `contains()` 用的是**同一个判据** ⇒ 建一次再判成员，答案逐条相同。
        # `verify()` 只读 ⇒ 一次调用内建一次集合不改语义。这是**不变量校验器**，在这里换判据是最坏的一类 bug——
        # 所以这一步是「先证明判据相同、再替换」，不是顺手优化。
        member = {p.name: set(p.keys()) for p in providers}
        if key is None:
            keys: list[EntityKey] = sorted(
                set(live) | {k for p in providers for k in p.keys()},
                key=lambda k: (k.kind, str(k.src_id)))
        else:
            keys = [key]

        # **一个身份两行活行** —— 「墓碑没落盘」那类损坏的**病根**。为什么必须单独报：`_live_rows` 把同一身份的多行**归堆成
        # 一个 list**，而主循环只看「这个身份在不在各投影里」⇒ 上面那种损坏被报成「**缺一条索引项**」（**症状**）。照着症状
        # 去修（`rebuild_indexes()`）会把复活的那一行**重新编进索引** ⇒ 两行活行被固化、报告**反而变绿**——一条会把人引向错误修法的报告。
        # 病根是「这个身份有 N 行活行」，所以缺口名字就写这个；而且只查 `keys` 里那些身份（单条校验时不该顺手报**别人**的重）。
        for current in keys:
            rows = live.get(current, ())
            if len(rows) > 1:
                gaps.append(Gap(current, (
                    f"同一身份有 {len(rows)} 行活行"
                    f"（墓碑没落盘？见 `row_segment` 的 `<段名>.del`）",)))

        for current in keys:
            missing: list[str] = []
            for projection in providers:
                if current.kind not in projection.kinds():
                    continue
                if current in member[projection.name]:
                    hits[projection.name] += 1
                elif (projection.name == VECTOR_PROJECTION
                        and self._nothing_to_vectorize(current, live)):
                    # **裁定①：这条实体没有东西可向量化 ⇒ 它不欠向量投影。** `expected_projections(kind)` 是按 **kind** 算的，
                    # 裁定① 把它改成**按实体**判——所以这一条既不进 `missing`、也**不进 `hits`**：它不是「验过了」，是「本来就不欠」。
                    # 不能只靠 `VectorProjection.contains`：那一个问「向量投影里有没有这一行」（**事实**），而这里问「该不该有」
                    # （**规范**）。混起来的话，一条有文本却没向量行的实体会被当成「没有文本」放行——那正是这条不变量要抓的缺口。
                    continue
                else:
                    missing.append(projection.name)
            missing.extend(self._derived_gaps(current, live.get(current, []), snapshot))
            if missing:
                gaps.append(Gap(current, tuple(missing)))
        # `structural` 是**整库**的读数（条目数 vs 行数是按 kind 算的），单条校验不做：拿「只扫了一个 kind 的行」去比「整棵
        # 索引的条目数」会凭空造出缺口。
        structural: tuple[str, ...] = ()
        if key is None:
            structural = (tuple(self._index_readings(live))
                          + tuple(self._row_count_readings())
                          + tuple(self._vector_readings())
                          + tuple(line for label, segment in self._all_graphs()
                                  for line in graph_gaps(segment, label=label))
                          + tuple(self._edge_readings(edges))
                          + tuple(self.recovered_short_readings()))
        return VerifyReport(gaps=tuple(gaps), unverified=self._unverified(providers),
                            structural=structural, checked=len(keys),
                            projections=tuple(sorted(hits.items())))

    # ------------------------------------------------------- 并行校验（全库模式）
    #
    # `mm-verify` 是全仓唯一一条"整库对账"的命令：19 棵 B+ 树索引 + 6 个 kind 的行段
    # 彼此独立，而它只回**小聚合**（计数、缺口清单）⇒ 天然可切。下面这一组函数就是那把
    # 切法；串行实现（上面 `verify()` 的主体）**一个字没删**，两条路共用同一批叶子函数。
    #
    # 为什么不用线程：8,516 次 `_read_page` + 58.9 万次 `_blob_to_key` + 21 万次
    # `json.loads` 全在纯 Python 里跑，GIL 不让它们重叠；Windows 上也只能用 spawn。

    #: 一个 kind 最多切成几片。**不是越多越好**：每多一片就要把该 kind 的**整棵索引树**
    #: 再扫一遍（片只带自己那段行，但 `_derived_gaps` 要整棵树的条目表），本机实测
    #: `user` 的 3 棵树扫一遍约 1.7 s；3 片时"行 1/3 + 树 × 1 + 派生 1/3"已经过了拐点。
    _MAX_PARALLEL_PIECES = 3

    def _parallel_reader_args(self) -> dict | None:
        """并行子进程**怎么只读地重开这个库**；不可并行 ⇒ `None`。

        子进程只做**读**，开库走 `recover="report"`：不取目录锁、不截孤儿尾巴、不建段
        （与 `mm-verify` 自己开库的口径同一个——也正因为如此，"父进程拿锁 + 若干只读
        子进程"是允许的形态）。所以这里只需要确认一件事：**父进程手上没有在飞的写事务**。
        有的话父进程的 `_row_at()` 看得见本批未提交的行与墓碑，而子进程看不见，两边的
        答案会不一样。一笔写事务中途调 `verify()` / `column_statistics()` 本来也不是
        性能场景，退回串行是正确的一条路。
        """
        if (self._txn_lock or self._pending or self._pending_seq is not None
                or self._pending_dead or self._pending_nodes is not None
                or self._pending_node_keys or self._pending_vector_rows
                or self._pending_row_ids or self._pending_versions):
            return None
        if not self.path.is_dir() or not (self.path / "schema.json").is_file():
            return None
        return {"path": str(self.path), "order": int(self.order)}

    def _parallel_verify_ready(self) -> bool:
        """全库校验能不能切给子进程（切法见 `_verify_via_parallel`）。"""
        # 只剩一个 kind 时切它只会多付一份启动税。
        if len(self._columns) < 2:
            return False
        # 外接图段（`attach_graph_segment`）的 `graph_gaps` 与本库的 `nodes` 映射无关，
        # 它的读数要和自有边段的读数按 `_all_graphs()` 的次序交错着报——那不在本轮的
        # 判据里，遇到就退回串行（只有"本库自己的边段"才切）。
        if self._graphs:
            return False
        # 调用方接上来的投影若不是本模块内置的那两个（`VectorProjection` /
        # `GraphProjection`），它们的 `keys()` 是任意外部实现：子进程里没有那个对象，
        # 键集只能在父进程算 ⇒ 切不动。遇到就退回串行。
        for projection in self._projections:
            if not isinstance(projection, (VectorProjection, GraphProjection)):
                return False
        return True

    def _verify_via_parallel(self) -> "VerifyReport | None":
        """把全库校验切给子进程；**切不动、或任何一步出岔子 ⇒ `None`（调用方退回串行）**。

        ## 切法

        一片 = **一个 kind 的一段行 + 它那几棵索引树 + 逐行的派生结构对拍**，再加一片
        「图」（边段 + `nodes` 映射 + 图投影的键集 + 两条图读数）。每一片只读自己那一份
        盘上的字节，只把**小东西**带回来：

        | 片 | 带回来的 | 为什么不带大的 |
        |---|---|---|
        | kind | 活行的 `src_id`（按行序、去重前）、"没有文本"那几行的 `src_id`、非空的派生缺口、每列"有值行数"、每棵树的条目数、行段长度 | **不带行 dict、不带索引条目表**：那正是整库 1.45 GB RSS 的来源，传回来等于把省下的内存又搬一遍 |
        | 图 | 边端点解析出的 `(src_id, dst_id)` 序列、图段/边段读数 | 同上：不带 `Edge` 对象、不带映射表 |

        父进程用这几张小表重建它**本来就一定要建**的那三样：键集合（并集 + 排序）、
        每个身份的行数（"一个身份两行活行"这条缺口）、逐键的投影成员判定。逐键判定必须
        在父进程做：`vector` / `graph` 两个投影的键集是**全库**的（跨 kind），子进程只
        看得见自己那一个 kind。

        ## 与串行实现的关系

        **判据一个字没改**：子进程调的还是 `_live_rows_and_alive_range`（`_live_rows_and_alive`
        的区间版，同一遍扫描、同一条 `_row_at` 判定）、`_index_entries_of`、
        `_index_covers`、`_derived_gaps`。父进程做的三件事在串行里也是父进程做的：键排序、
        投影归属、读数拼装。次序逐条对齐：缺口先报"同一身份两行活行"（按 `keys` 顺序）、
        再报逐键缺投影（同一顺序）；派生缺口明细按**行号序**，而片是按行号切的、父进程按
        `start` 拼回来 ⇒ 同一个身份跨片合并后仍是行号序。

        ## 负载不均怎么办

        规格是"一个 kind 一片"，但真库上最大的一个 kind（`user`：126,308 行 × 18 列）
        占全部工作量的一半，只按 kind 切会让它一个人压住关键路径。所以**行多的 kind 再
        按行号切成几片**（见 `_verify_tasks`）。

        返回 `None` 的三条路都在这里：不可切、开关说不行、**任何异常**（子进程崩 / IPC
        失败 / 池建不起来 / 子进程看到的行数与父进程对不上）。第三条是红线：并行是加速，
        不是判据——它**绝不打印、绝不改输出、绝不改退出码**，只是白跑一遍串行。
        """
        if not self._parallel_verify_ready():
            return None
        args = parallel.reader_args(self)
        if args is None:
            return None
        try:
            return self._verify_parallel_report(args)
        except parallel.ParallelUnavailable:
            return None
        except Exception:
            # **红线**：任何并行侧的岔子都退回串行。不打印——stdout/stderr 必须与串行
            # 逐字节相同，否则 `mm-verify --json` 的消费者会看到一条与他无关的告警。
            return None

    def _verify_tasks(self, args: dict, kinds: list) -> list:
        """这次校验的任务表（**按估算工作量降序**：池子的头几片就该是最长的）。

        工作量是**元数据估的**，不读盘：`行数 × (列数 + 索引列数 + 1)`——行数×列数就是
        `_kind_histograms`/`_derived_gaps` 那种"每行每个值过一次"的量级，加上的索引列数
        是"每行每棵索引查一次"。图那一片按"一条边 ≈ 4 个行-列单元"估（解一条记录 +
        映射里两次查 + 键集一次构造 + 边段读数一次判），17 B 一条记录（见第 2 项的块读）。

        切几片：`ceil(该 kind 权重 / 每进程平均权重)`，上限 `_MAX_PARALLEL_PIECES`；
        片的边界是**行号**，最后一片的 `end=None`（= 一直到段尾：report 模式不截孤儿
        尾巴，那几条只有最后一片看得见，串行实现会读到，这里也必须读到）。
        """
        weights = {}
        for kind in kinds:
            columns = len(self._columns.get(kind, ()))
            indexes = len(self._declared_indexes(kind))
            rows = int(self._committed.committed_rows.get(kind, 0))
            weights[kind] = max(1, rows * (columns + indexes + 1))
        target = max(1, sum(weights.values()) // max(1, parallel.worker_count()))
        tasks: list = []
        for kind in kinds:
            weight = weights[kind]
            pieces = 1
            if weight > target:
                pieces = min(self._MAX_PARALLEL_PIECES,
                             max(1, (weight + target - 1) // target))
            rows = int(self._committed.committed_rows.get(kind, 0))
            starts = [rows * index // pieces for index in range(pieces)] + [None]
            for index, start in enumerate(starts[:-1]):
                tasks.append({"what": "kind", "path": args["path"], "order": args["order"],
                              "kind": kind, "start": start, "end": starts[index + 1],
                              "weight": weight / pieces})
        if self._graph_segs:
            graph_weight = 0
            for relation in self._graph_segs:
                path = self.path / f"{relation}{EDGE_SUFFIX}"
                if path.is_file():
                    graph_weight += 4 * (path.stat().st_size // 17)
            tasks.append({"what": "graph", "path": args["path"], "order": args["order"],
                          "kind": None, "start": 0, "end": None,
                          "weight": max(1, graph_weight)})
        tasks.sort(key=lambda task: task["weight"], reverse=True)
        return tasks

    def _verify_parallel_report(self, args: dict) -> "VerifyReport":
        """派工 → 收结果 → 拼报告（**拼装的每一处都对着串行那段代码抄**）。"""
        kinds = list(self._columns)
        results = parallel.map_tasks(_verify_task_worker, self._verify_tasks(args, kinds))
        return self._assemble_parallel_report(results, kinds)

    def _assemble_parallel_report(self, results: list, kinds: list) -> "VerifyReport":
        """子进程带回来的小表 → `VerifyReport`（与 `verify()` 串行那段逐条对齐）。

        ⚠️ 这里**不是**第二份判据实现：键集合、投影归属、"该不该有向量"三件事在串行里
        也是父进程做的；这里只是把"行段怎么读、索引怎么扫、缺口怎么算"换成子进程带回来
        的结果。措辞与读数走共用的小函数（`_index_reading_line`），不在这里重抄。

        ## 为什么是**集合代数**而不是逐键循环

        串行那段要按 `keys` 的次序逐条判 36 万个键，而真库上**一个缺口都没有**：逐键走过
        一遍只是在为"绝大多数键什么都不缺"付 36 万次字典查找。这里换成"每个投影的成员集
        减去候选集"——`X = 候选 - 成员` 由 C 层算，真库上 `X` 是空集，于是**一条缺口也不
        逐条判**；只在 `X` 非空时才对那几个键走一遍。次序仍然逐条相同：缺口集合相同 + 同
        一把排序键 `(kind, str(src_id))`（串行那 36 万个键也是按这一把排的）。

        两条口径要在改这里时一起读：`checked` 是**并集**大小（不是行的条数）；`hits` 只数
        "kind 在这个投影认的那几个里"的成员（串行 `if current.kind not in projection.kinds():
        continue` 那一句）。
        """
        pieces: dict = {kind: [] for kind in kinds}
        graph = None
        for result in results:
            if result["what"] == "graph":
                graph = result
            else:
                pieces[result["kind"]].append(result)
        # 每个 kind 一张 `src_id` 集合 + 每身份行数 + "没有文本"的行数
        rows_of: dict = {}
        counts: dict = {}
        no_text: dict = {}
        derived: dict = {}          # (kind, src_id) → 缺口名（行号序 + 首见序，与串行同一份）
        wanted: dict = {}
        entries: dict = {}
        segment_len: dict = {}
        for kind in kinds:
            live_ids: set = set()
            kind_counts: dict = {}
            kind_no_text: dict = {}
            for piece in sorted(pieces[kind], key=lambda item: item["start"]):
                if piece["segment_len"] is not None:
                    segment_len[kind] = piece["segment_len"]
                for src_id in piece["src_ids"]:
                    live_ids.add(src_id)
                    kind_counts[src_id] = kind_counts.get(src_id, 0) + 1
                for src_id in piece["notext"]:
                    kind_no_text[src_id] = kind_no_text.get(src_id, 0) + 1
                for src_id, missing in piece["derived"]:
                    holder = derived.get((kind, src_id))
                    if holder is None:
                        holder = derived[(kind, src_id)] = []
                    for name in missing:
                        if name not in holder:
                            holder.append(name)   # 行号序 + 首见序 ⇒ 与串行同一份次序
                for column, count in piece["wanted"].items():
                    slot = (kind, column)
                    wanted[slot] = wanted.get(slot, 0) + count
                for column, count in piece["entries"].items():
                    entries.setdefault((kind, column), count)   # 每片扫的是同一棵树
            rows_of[kind] = live_ids
            counts[kind] = kind_counts
            no_text[kind] = kind_no_text
        # 两个投影的键集是**全库**的（跨 kind），只能在父进程算；图投影的键由子进程把
        # 端点解析成 `src_id` 之后带回来（映射表不回来）。
        vector_of: dict = {}
        graph_of: dict = {}
        for projection in self._projections:
            if isinstance(projection, VectorProjection):
                for key in self.vector_live_rows():
                    vector_of.setdefault(key.kind, set()).add(key.src_id)
            else:
                graph_ids = graph_of.setdefault("follow", set())
                for pair in graph["pairs"]:
                    graph_ids.add(pair)
        provider_order = [ROW_PROJECTION] + [projection.name for projection in self._projections]
        provider_kinds: dict = {ROW_PROJECTION: frozenset(self._columns)}
        for projection in self._projections:
            provider_kinds[projection.name] = projection.kinds()

        def members(name: str) -> dict:
            if name == ROW_PROJECTION:
                return rows_of
            if name == VECTOR_PROJECTION:
                return vector_of
            return graph_of

        hits: dict = {}
        for name in provider_order:
            found = 0
            for kind, ids in members(name).items():
                if kind in provider_kinds[name]:
                    found += len(ids)
            hits[name] = found
        # 每个 kind 的**候选集**（行 ∪ 向量 ∪ 图）：缺口只可能出现在这些键上。
        # 投影的键集里若有本库 schema 没有的 kind（脏数据），它会以"空行集"的 kind 出现。
        candidates_of: dict = {}
        for kind in set(rows_of) | set(vector_of) | set(graph_of):
            merged = set(rows_of.get(kind, ()))
            merged.update(vector_of.get(kind, ()))
            merged.update(graph_of.get(kind, ()))
            candidates_of[kind] = merged
        checked = sum(len(candidates) for candidates in candidates_of.values())
        # ---- 缺口（1）：一个身份两行活行（按 keys 的次序）----
        multi = [(kind, src_id) for kind in counts
                 for src_id, count in counts[kind].items() if count > 1]
        multi.sort(key=lambda item: (item[0], str(item[1])))
        gaps: list[Gap] = [
            Gap(EntityKey(kind, src_id), (
                f"同一身份有 {counts[kind][src_id]} 行活行"
                f"（墓碑没落盘？见 `row_segment` 的 `<段名>.del`）",))
            for kind, src_id in multi]
        # ---- 缺口（2）：逐键缺投影 + 派生结构缺口（按 keys 的次序）----
        # 每个投影缺哪些键 = 候选集 - 成员集；**vector 那一支**再减掉"这一条没有任何文本"
        # （裁定①：没有文本的实体不欠向量投影，连 hits 也不进）。
        missing_of: dict = {}
        for kind, candidates in candidates_of.items():
            for name in provider_order:
                if kind not in provider_kinds[name]:
                    continue
                absent = candidates - members(name).get(kind, _EMPTY_IDS)
                if name == VECTOR_PROJECTION:
                    absent = absent - self._keys_without_text(kind, counts, no_text)
                for src_id in absent:
                    missing_of.setdefault((kind, src_id), []).append(name)
        # 派生结构缺口（子进程算好的，只带非空的那些）按串行次序接在后面：
        # `missing.extend(self._derived_gaps(...))` 在串行里也是接在投影缺口之后。
        for (kind, src_id), names in derived.items():
            holder = missing_of.setdefault((kind, src_id), [])
            for name in names:
                if name not in holder:
                    holder.append(name)
        for kind, src_id in sorted(missing_of, key=lambda item: (item[0], str(item[1]))):
            names = missing_of[(kind, src_id)]
            if names:
                gaps.append(Gap(EntityKey(kind, src_id), tuple(names)))
        graph_gaps_lines = tuple(graph["graph_gaps"]) if graph is not None else ()
        edge_lines = tuple(graph["edge_readings"]) if graph is not None else ()
        structural = (tuple(self._parallel_index_readings(kinds, wanted, entries))
                      + tuple(self._row_count_readings(segment_len))
                      + tuple(self._vector_readings())
                      + graph_gaps_lines
                      + edge_lines
                      + tuple(self.recovered_short_readings()))
        providers: list[Projection] = [
            _SnapshotProjection(name, provider_kinds[name], _EMPTY_IDS)
            for name in provider_order]
        return VerifyReport(gaps=tuple(gaps), unverified=self._unverified(providers),
                            structural=structural, checked=checked,
                            projections=tuple(sorted(hits.items())))

    def _keys_without_text(self, kind: str, counts: dict, no_text: dict) -> set:
        """这个 kind 里"**一行文本都没有**"的那些 `src_id`（`_nothing_to_vectorize` 的并行版）。

        三个"不敢放行"的分支与 `_nothing_to_vectorize` 同一条口径：库上没记这个 kind 的
        文本列 ⇒ 一个都不放行（空集）；这个身份一行活行都没有 ⇒ 也不是"没有文本"；否则
        **"没有文本的行数 == 行数"**。子进程带回来的是行级的 "哪几行没有文本"，这里按行数
        比出来（跨片也是行数相加，所以跨片撕裂的损坏同样算得对）。
        """
        if self.vector_text.get(kind) is None:
            return _EMPTY_IDS
        absent = no_text.get(kind, {})
        return {src_id for src_id, count in counts.get(kind, {}).items()
                if count and absent.get(src_id, 0) == count}

    def _parallel_index_readings(self, kinds: list, wanted: dict, entries: dict) -> list[str]:
        """`_index_readings` 的**并行版**：条目数与"有值行数"由子进程带回来，这里只排次序。

        措辞与判据走同一个 `_index_reading_line`（串行那条路也是它），所以两边不可能在
        "哪一列报、报什么"上分叉。索引文件不在时**不报**——与串行同一条（那件事
        `_derived_gaps` 已经逐条报过了）。
        """
        out: list[str] = []
        for kind in kinds:
            for column in (PK_COLUMN,) + self._declared_indexes(kind):
                count = entries.get((kind, column))
                if count is None:
                    continue
                line = _index_reading_line(kind, column, count, wanted.get((kind, column), 0))
                if line is not None:
                    out.append(line)
        return out

    def _verify_kind_piece(self, kind: str, start: int, end: int | None) -> dict:
        """**一片** kind 的工作（子进程里跑）：行段一段 + 该 kind 的索引树 + 派生缺口。

        返回的东西全是**小表**（`src_id` 列表、计数、缺口名），行 dict 与索引条目表留在这
        个进程里、随手丢掉——那正是"峰值内存不翻倍"的关键（见 `_verify_via_parallel`）。
        """
        live, alive = self._live_rows_and_alive_range(kind, start, end)
        columns = (PK_COLUMN,) + self._declared_indexes(kind)
        entries = {column: self._index_entries_of(kind, column) for column in columns}
        snapshot = _IndexSnapshot(entries={kind: entries}, alive=alive)
        text_column = self.vector_text.get(kind)
        src_ids: list = []
        no_text: list = []
        derived: list = []
        for key, rows in live.items():
            missing = self._derived_gaps(key, rows, snapshot)
            for row in rows:
                src_ids.append(key.src_id)
                if text_column is not None and not row.get(text_column):
                    no_text.append(key.src_id)
            if missing:
                derived.append((key.src_id, tuple(missing)))
        wanted: dict = {}
        counted: dict = {}
        for column in columns:
            table = entries[column]
            if table is None:
                continue
            counted[column] = sum(len(row_ids) for row_ids in table.values())
            wanted[column] = sum(1 for row in alive.values() if row.get(column) is not None)
        if (self.path / f"{kind}{ROW_SUFFIX}").is_file():
            segment_len = len(self._rows_of(kind))
        else:
            segment_len = None                 # 没有行段：`_live_rows_and_alive_range` 一行都没读
        return {"what": "kind", "kind": kind, "start": start, "end": end,
                "src_ids": src_ids, "notext": no_text, "derived": derived,
                "wanted": wanted, "entries": counted, "segment_len": segment_len}

    def _verify_graph_piece(self) -> dict:
        """**图那一片**（子进程里跑）：边段 + `nodes` 映射 + 图投影键集 + 两条图读数。

        `pairs` 是边端点**解析成 src_id 之后**的 `(起点, 终点)` 序列：父进程用它重建
        `EntityKey("follow", pair)` 的键集（与 `GraphProjection._keys` 同一份判据——端点
        没有节点号就跳过）。不带 `Edge` 对象、不带映射表。
        """
        edges = self._edge_snapshot()
        mapping = self._node_map()
        pairs: list = []
        for records in edges.values():
            for edge in records:
                if edge.src not in mapping.reverse or edge.dst not in mapping.reverse:
                    continue                      # 端点没有节点号 ⇒ 这条边回不到身份
                pairs.append((mapping.reverse[edge.src].src_id,
                              mapping.reverse[edge.dst].src_id))
        gap_lines = [line for label, segment in sorted(self._graph_segs.items())
                     for line in graph_gaps(segment, label=label)]
        return {"what": "graph", "pairs": pairs, "graph_gaps": gap_lines,
                "edge_readings": list(self._edge_readings(edges))}

    def _row_count_readings(self, lengths: dict | None = None) -> list[str]:
        """**提交点说有多少行 vs 行段里真的有多少条记录**（下游对拍）。不变量：`committed_rows[kind] <= len(<kind>.rows 段)`。

        * 正常库**相等**；事务在飞时段里多出本批刚追加的行（仍然 ≥）；
        * 迁移库相等（`seq = 0` 的基线覆盖全部回填行）；
        * 只有「提交点被改大」或「行段短了/整份没了」才违反。

        ## ⚠️ 这一格现在是**结构上不可达（防御性）**

        行段的形状门在 `read_committed()` / `read_uncommitted()` / `get_row()` / `AS OF` 视图这**四个读口**的共用入口上先报 `Corrupt`，所以 `uncommitted_rows` 不可能再变成负数。这条缺口因此是**防御性**的：它防的是「将来有人把某个读口的门删掉、只剩这里还在看」；`verify()` 本身**不做形状门**（诊断口不许因为库坏了就打不出报告），所以它仍然会把这一格报出来，作为「读口为什么拒绝服务」的解释。

        **只报 `>` 一个方向**：`committed_rows` 小于段里行数不是损坏（那正是「有未提交的行」）。`counted == 0` 跳过——六个 kind 在空库上都是 0，而它们本来就没有行段。

        **段文件整份不在 ⇒ 跳过**：那是 `recovered_short` 已经在报的事，两条读数说同一件事只会让一个缺口看起来像两个。

        ⚠️ `_live_rows()` 已经把有段文件的 kind 都打开了，所以 `len()` 通常是缓存命中；这一格不额外扫段。

        `lengths`（并行路径用）：`{kind: 行段长度}`，由子进程带回来——那些段子进程已经打开
        并扫过一遍，父进程再为同一个数字开一次段等于把 158 MB 的偏移表重扫一遍。不传 ⇒
        照旧现打开（串行路径一个字没变）。
        """
        out: list[str] = []
        for kind, counted in sorted(self._committed.committed_rows.items()):
            if counted == 0:
                continue
            path = self.path / f"{kind}{ROW_SUFFIX}"
            if not path.is_file():
                continue            # 整份缺：`recovered_short` 的领域（R4，不双报）
            rows = lengths[kind] if lengths is not None else len(self._rows_of(kind))
            if counted > rows:
                out.append(
                    f"提交点说 {kind} 有 {counted} 行，而 {path.name} 里只有 {rows} 行"
                    f"——`committed_rows` 与事实来源不一致（提交点被改大，或行段短了/"
                    f"没了）。⚠️ 这一格是**结构上不可达（防御性）**：F1 之后 `read_committed()`"
                    f"/ `read_uncommitted()` / `get_row()` / `AS OF` 的形状门会先报 `Corrupt`"
                    f"（`uncommitted_rows` 恒 ≥ 0）；`verify()` 不做形状门，所以它仍会把这一"
                    f"格报出来，作为「读口为什么拒绝服务」的解释")
        return out

    def _vector_readings(self) -> list[str]:
        """向量投影的两条读数（I-MODEL 的「恰好一行」+ I-IDS 同形的行数相符）。

        - **恰好一行**：同一个身份换过一条向量之后，旧行必须**记成死行**。只追加不记死的实现，两行都是活的，而 `contains()` 照样回答「有」——缺口一条都不报。
        - **行数相符**：`vectors.ids` 的行数 × `dim×4` 必须正好是 `vectors.seg` 的字节数。两者不符时，第 N 行取到的就是**别人的向量**，而距离算出来照样是个数。
        """
        dim = self._committed.vector_dim
        if dim is None:
            return []
        out: list[str] = []
        dead = self._committed_vector_dead()
        seen: dict = {}
        # 口径与 `vector_live_rows()` 一致（**已提交的 + 本批已追加的**）：`verify()` 在一次写事务中途被调用时，
        # 两个读数不该各说各话（一个含本批、一个不含）。
        all_ids = self._all_vector_ids()
        for row, item in enumerate(all_ids):
            if row in dead:
                continue
            if item in seen:
                out.append(
                    f"{VECTOR_IDS} 里 {item.kind}:{item.src_id} 有不止一行"
                    f"（行号 {seen[item]} 与 {row}）——I-MODEL 要的是**恰好一行**")
            else:
                seen[item] = row
        path = self.path / VECTOR_FILE
        size = path.stat().st_size if path.is_file() else 0
        want = len(all_ids) * dim * 4
        if size != want:
            out.append(f"{VECTOR_FILE} 有 {size} 字节，而 {VECTOR_IDS} 里的 "
                       f"{len(all_ids)} 行按 {dim} 维算是 {want} 字节"
                       f"——行数与字节数对不上时，第 N 行取到的是别人的向量")
        return out

    def _edge_readings(self, edges: dict | None = None) -> list[str]:
        """本库边段与 `nodes` 映射的对拍（「反向也要有」）。

        只量**本库自己的**边段：外接的图段用的是**别人的**节点号空间，拿本库的映射去量它只会得到一堆假缺口。

        `edges` 是这一次 `verify()` 已经解析过的那一份边记录（`_edge_snapshot`）；不给就现读一遍。
        逐条点名的判据与次序都没变：同一条边、同一个节点号、同一句缺口。
        """
        mapping = self._node_map()
        out = list(mapping.problems)
        out.extend(f"{name}：盘上有这个边段，但 {name[:-len(EDGE_SUFFIX)]!r} 没在 "
                   f"`EDGE_KINDS` 里注册——不知道它是什么关系，也就没法验它"
                   for name in self.unregistered_edges)
        if edges is None:
            edges = self._edge_snapshot()
        for relation, segment in sorted(self._graph_segs.items()):
            for edge in edges.get(relation, ()):
                for node in (edge.src, edge.dst):
                    if node not in mapping.reverse:
                        out.append(
                            f"{segment.path.name} 的第 {edge.edge_id} 条边用了节点 {node}，"
                            f"而 {NODE_FILE} 里没有它——从图查询拿到的结果回不到"
                            f"关系/向量两侧")
        return out

    def recovered_short_readings(self) -> list[str]:
        """提交点说有的字节、盘上没有的那些（**真丢数据**，不是孤儿尾巴）。

        孤儿尾巴（比提交点多）**不进报告**：截掉它是**正确的恢复**，把它报成缺口会让一个刚崩过、恢复得完好的库看起来「不 ok」。丢了数据（比提交点少）不一样，它是这个库真的处于一种坏状态。
        """
        return [f"{name}: 比提交点少 {missing} 字节——提交过的字节不见了"
                for name, missing in self.recovered_short]

    def _live_rows(self, kinds=None) -> dict[EntityKey, list[dict]]:
        """**事实来源那一侧**：逐行扫段，活着的行按身份归堆（墓碑行不进）。

        不走主键索引：走索引的话，「主键索引缺一条」会表现成「这条实体没有行」——同一处损坏被报成另一个投影的缺口。
        """
        return self._live_rows_and_alive(kinds)[0]

    def _live_rows_and_alive(self, kinds=None):
        """与 `_live_rows` **同一遍扫描**，额外给出 `{(kind, 行号): 载荷}`（活行）。

        为什么两样一起给：派生结构对拍的判据是「索引里那条条目指着的**行号**，那一行还活着吗、身份与值对不对得上」——
        而「哪些行活着、第几行是谁」这件事 `_live_rows` 这一遍已经逐行问过 `_row_at()` 了。再从那批行号回读一遍
        盘就是同一件事做两遍（整库实测多读 216,461 行）。两样一起返，**判据一个字都没改**：
        进 `alive` 的仍然是 `_row_at()` 返回非空的那一行（墓碑行为 `{}`，不进），归堆顺序仍是行号升序
        ⇒ `_live_rows` 给出的键与值逐条不变。

        `preload()` 把「逐行一次 pread」换成「整段一次读」，载荷字节逐条相同（`read_raw()` 的契约没变，
        墓碑行的字节本来也永在——见那里的说明）；**取数仍然是一次 `_row_at` 算一次**（`row_reads` 的口径不改）。
        """
        found: dict[EntityKey, list[dict]] = {}
        alive: dict[tuple[str, int], dict] = {}
        for kind in self._columns:
            if kinds is not None and kind not in kinds:
                continue
            if not (self.path / f"{kind}{ROW_SUFFIX}").is_file():
                continue          # 一个字节都还没写过：**校验不建文件**（见 verify 的用例）
            segment = self._rows_of(kind)
            segment.preload()
            for row_id in range(len(segment)):
                row = self._row_at(kind, row_id)
                if row:
                    alive[(kind, row_id)] = row
                    found.setdefault(EntityKey(kind, row[PK_COLUMN]), []).append(row)
        return found, alive

    def _live_rows_and_alive_range(self, kind: str, start: int, end: int | None):
        """`_live_rows_and_alive` 的**行区间版**（并行校验的每一片只扫自己那一段）。

        与那一个**同一批判定**：同一遍 `_row_at()`、同样的"墓碑行不进"、归堆仍是行号升序
        （`found` 的每个身份下按行号升序）。差别只有两个：只看一个 kind、只看 `[start, end)`
        这段行号。`end=None` = 一直到段尾——**最后一片用它**：段里可能比提交点长（孤儿
        尾巴在 `report` 模式下不截），那几条只有最后一片看得见，串行实现会读到，这里也必须
        读到。片的边界由父进程按提交点数出来（见 `_verify_tasks`），与这里用 `len(segment)`
        对不上的情形（库在这期间被截过 / 提交点与段对不上）**当场抛**，由
        `_verify_via_parallel` 退回串行——串行会照旧把这类损坏按它自己的判据报出来。
        """
        found: dict[EntityKey, list[dict]] = {}
        alive: dict[tuple[str, int], dict] = {}
        if not (self.path / f"{kind}{ROW_SUFFIX}").is_file():
            return found, alive      # 一个字节都还没写过：**校验不建文件**（同 `_live_rows_and_alive`）
        segment = self._rows_of(kind)
        segment.preload()
        total = len(segment)
        if end is None:
            end = total
        if start > total or end > total:
            raise RuntimeError(
                f"并行校验的行区间 [{start}, {end}) 越界：{kind} 段里只有 {total} 行"
                f"——父进程数出来的行数与子进程看到的不一样（退回串行）")
        for row_id in range(start, end):
            row = self._row_at(kind, row_id)
            if row:
                alive[(kind, row_id)] = row
                found.setdefault(EntityKey(kind, row[PK_COLUMN]), []).append(row)
        return found, alive
    def _nothing_to_vectorize(self, key: EntityKey, live: dict) -> bool:
        """这条实体**没有任何文本** ⇒ 它没有东西可向量化。

        判「有没有文本」问的是**装载器算向量用的那一列**（建库时记进 `schema.json` 的 `vector_text`）——**不另发明一套「什么算空」**：与 `loader.contents_rows()` 那句 `if not body: continue` 同一条口径（**假值**即空，不做 strip）。

        三个「**不敢放行**」的分支都要留着，每一个都对应一种会**静默漏报缺口**的读法：

        * 库上**没记**这个 kind 的文本列（迁出来的真库就是这样）⇒ **否**：退回「可向量化的实体都要有向量行」。把它读成「没有文本」会让**每一个**缺向量的实体都被放行。
        * 这条实体在**行投影里根本没有行** ⇒ **否**：那时「它有没有文本」无从得知，而它真正缺的是 `row`。
        * 行里那一列**有值** ⇒ **否**：有文本就该有向量，缺了是缺口——那正是这条不变量要抓的那一类。
        """
        column = self.vector_text.get(key.kind)
        if column is None:
            return False
        rows = live.get(key) or []
        if not rows:
            return False
        return all(not row.get(column) for row in rows)

    def _index_snapshot(self, kinds, alive: dict | None = None) -> "_IndexSnapshot":
        """这一次校验用的**派生结构快照**：每棵索引的全部条目 + 行段里活着的行（按行号）。

        ## 为什么是「整棵扫一遍」而不是「逐键 `get`」

        `_derived_gaps` 原来的形状是「**每个实体的每一列**都对那棵索引下一次树」：整库 580,620 次
        `BTreeFile.get()`，每次都从根下来，而每一条命中又被要求「把那一行从盘上再读一遍」。
        要回答的问题其实是**整棵索引**的性质——「这条键在不在、指的行还活着吗、身份与值对得上吗」
        ——所以一条索引只需要**一次全量 range 扫描**（走叶子链），把 `索引键 → 行号` 收进一张表；
        之后每条实体的每一列都是一次字典查表。

        判据逐条相同（见 `_index_covers`）：同一条目的同一批行号、同两条比较（身份 + 值），连行号的
        次序都是叶子链里的原序。差别只在「下树」与「读行」这两件重复动作被摊平了。

        `kinds` 里没有的 kind 不扫：`_derived_gaps` 对它一条都不问（行段里没有活行 ⇒ 那两层循环一次都不进）。
        """
        if alive is None:
            _live, alive = self._live_rows_and_alive(kinds)
        entries: dict[str, dict[str, dict | None]] = {}
        for kind in self._columns:
            if kind not in kinds:
                continue
            entries[kind] = {column: self._index_entries_of(kind, column)
                             for column in (PK_COLUMN,) + self._declared_indexes(kind)}
        return _IndexSnapshot(entries=entries, alive=alive)

    def _index_entries_of(self, kind: str, column: str) -> dict | None:
        """一棵索引的**全部条目**：`索引键 → [行号, …]`（按叶子链里的原序）。索引文件不在 ⇒ `None`。

        下界键用 `("",)`：它比任何真实索引键都小（键是 `(kind, 值的保序形式, src_id)` 三段，kind 非空），
        所以 `range()` 走的就是**整棵树的叶子链**——与 `stats()` 数条目走的是同一条链、同一批条目。
        """
        index = self._index_if_present(kind, column)
        if index is None:
            return None
        found: dict[tuple, list[int]] = {}
        for index_key, row_id in index.range(_SCAN_EVERY_KEY):
            found.setdefault(index_key, []).append(row_id)
        return found

    def _derived_gaps(self, key: EntityKey, rows: list[dict],
                      snapshot: "_IndexSnapshot | None" = None) -> list[str]:
        """这条实体的行与**派生结构**（B+ 树索引）对得上吗。

        每一列单独报（`index:voteup_count`）：只报「索引有问题」的话，调用方还得自己猜是哪一列的那个文件坏了。行本身缺了就不在这里报——那是行投影的缺口，同一件事报两遍会让「缺口数」这个读数失去意义。

        `snapshot` 是这次 `verify()` 的派生结构快照（每棵索引的全部条目 + 活行）。不给就为这个 kind
        **现扫一遍**（`_index_snapshot`）——判据一样，只是慢；留给单独调用这层的场合。
        """
        if key.kind not in self._columns or not rows:
            return []
        if snapshot is None:
            snapshot = self._index_snapshot([key.kind])
        entries = snapshot.entries.get(key.kind) or {}
        missing: list[str] = []
        for row in rows:
            for column in (PK_COLUMN,) + self._declared_indexes(key.kind):
                value = row.get(column)
                if value is None:
                    continue                      # None 不进索引（Task 5 的裁定）
                index_entries = entries.get(column)
                if index_entries is None:         # 这棵索引文件不在（`_index_if_present` 说没有）
                    name = f"index:{column}"
                    if name not in missing:
                        missing.append(name)
                    continue
                if not self._index_covers(index_entries, key, column, value, snapshot.alive):
                    name = f"index:{column}"
                    if name not in missing:
                        missing.append(name)
        return missing

    def _index_covers(self, entries: dict, key: EntityKey, column: str, value,
                      cache: dict | None = None) -> bool:
        """这棵索引里有没有一条**指向活着的那一行**的条目。

        两条都要对上：**身份**（`PK_COLUMN`）与**值**。只对值不对身份的话，低基数列上「同值的另一条实体」就会被当成覆盖（真数据里 `voteup_count = 0` 有 368 条）。指向墓碑行的旧条目也不算覆盖（那种条目读路径只会跳过它，谁也不会回收）。

        ## 两处替换（判据逐条不变）

        * `index.get(_idx_key(...))` → `entries.get(_idx_key(...))`：`entries` 就是**这一棵索引**
          （`_index_entries_of`）整棵扫出来的 `索引键 → 行号` 表。原来每问一条实体就下一次树，
          整库 580,620 次；现在一次全量扫描，问的时候是查表。行号的次序仍是叶子链里的原序。
        * `cache`：**这一次校验已经读下来的活行**（`_live_rows_and_alive` 的 `alive`，按
          `(kind, 行号)` 键）。命中就走缓存，没命中仍然走 `self._row_at()`——**那一行读不到、或者
          条目指向的行号越界，还是同一条路、同一句错**。墓碑行不在缓存里，`_row_at()` 会给 `{}`，
          于是照旧 `continue`（指向墓碑行的旧条目不算覆盖）。
        """
        for row_id in entries.get(_idx_key(value, key), ()):
            slot = (key.kind, row_id)
            if cache is not None and slot in cache:
                row = cache[slot]
            else:
                row = self._row_at(key.kind, row_id)
                if cache is not None:
                    cache[slot] = row
            if not row:
                continue
            if row.get(PK_COLUMN) != key.src_id or row.get(column) != value:
                continue
            return True
        return False

    def _index_readings(self, live: dict[EntityKey, list[dict]]) -> list[str]:
        """派生结构的**全局读数**：每棵索引的条目数 vs 行段里「这一列有值」的行数。

        这一条抓的是实体级那层抓不到的一类：**指向「根本没有这一行」的陈旧条目**（以及重复条目）。索引文件不在时**不报**——那件事 `_derived_gaps` 已经逐条报过了，两处都报会让「缺口数」这个读数失去意义。
        """
        out: list[str] = []
        for kind in self._columns:
            rows = [row for key, group in live.items() if key.kind == kind for row in group]
            for column in (PK_COLUMN,) + self._declared_indexes(kind):
                index = self._index_if_present(kind, column)
                if index is None:
                    continue
                entries = index.stats()["entries"]
                wanted = sum(1 for row in rows if row.get(column) is not None)
                line = _index_reading_line(kind, column, entries, wanted)
                if line is not None:
                    out.append(line)
        return out

    def _unverified(self, providers: list[Projection]) -> tuple[str, ...]:
        """这个库**该验、但今天没有投影可验**的名字。显式报出来，不静默。

        - 每个 kind 该有哪些投影由 `expected_projections` 决定；没有提供者覆盖的那些名字进这里。
        - 有图段**但没有 `nodes` 映射段**时还多一个 `node`：边记录里的端点是 i64，回不到 `EntityKey`，逐条实体级的图投影验不了。映射段一落地（`put_edge()` 之后）它就不在这里了——**「验过了」与「验不了」必须分得开**。
        """
        names: set[str] = set()
        for kind in self._columns:
            for name in expected_projections(kind):
                if not any(projection.name == name and kind in projection.kinds()
                           for projection in providers):
                    names.add(name)
        if (self._graphs or self._graph_segs) and not self._node_map().forward:
            names.add(NODE_PROJECTION)
        return tuple(sorted(names))


# ============================================================================
# AS OF：引擎层的只读视图（spec-1 §5 / §6.1；D-08 只做引擎层）
# ============================================================================

def _alive_at(dead: int | None, seq: int) -> bool:
    """这一版在 `seq` 那一刻**还活着**吗：`dead is None` 或 **`dead > seq`**。

    这是全仓**唯一**一处「死没死」的比较（`HISTORY --as-of` 与 `AS OF` 都调它）：分两份写的话，「死在那之后仍活着」会在两个读口各漂一次，而漂法（`>` 与 `>=`）只在「恰好死在 `seq`」那一格上分叉——那一格正是墓碑生效的边界。

    ⚠️ `dead == seq` ⇒ **已经死了**：`seq 2` 删掉的那一行，`AS OF 2` / `HISTORY AS OF 2` 都必须当它不在。写成 `dead >= seq` 会让「死在 s」的行在 s 的视图里继续可见，而那只差一格、很难在没人刻意造的夹具上现形。
    """
    return dead is None or dead > seq


def _visible_at(born: int, dead: int | None, seq: int) -> bool:
    """`AS OF seq` 的**唯一**可见性谓词（**行与向量共用**这一处比较逻辑）。

    契约：`born <= seq 且（dead is None 或 dead > seq）`。

    ⚠️ `dead > seq` **不是** `dead >= seq`：`seq 2` 删掉的那一行，`AS OF 2` 必须**读不到**——它死在 2 的那一刻就已经不在 2 的视图里了。「死没死」那半边由 **`_alive_at()` 一处**回答，本函数只多做 `born` 那一半。

    `born` / `dead` 都是 **`seq` 坐标**（不是行号）：行侧的 `born` 来自 `versions.log` 的区间反查、`dead` 来自 `.rows.del` 的 `death_seq`；向量侧两个坐标来自 `vectors.ids` 与 `vector_dead.log`。两个投影走同一个函数 ⇒ `git grep '_visible_at('` 只能找到这一处比较。
    """
    return born <= seq and _alive_at(dead, seq)


class ReadState:
    """可见性水位的**只读读数**（`read_committed()` / `read_uncommitted()` 的返回值）。

    ## 它是**读数**，不是跟着提交点走的活视图

    三样东西都在 `MultiModelStore._read_state()` 里一次算完，之后这个对象不再碰库：`keys()`（那一刻可见的身份，按 `(kind, str(src_id))` 排序）、`vectors()`（那一刻可见的向量行，返回副本）、`uncommitted_rows`（**本批**已追加、还没提交的**行数**）。

    要「在任意时刻重新回答」的视图用 `read_at(seq)`；两者不共用缓存：`ReadState` 拿着的是调用那一刻的元组/字典，提交点再换也不会变。

    ⚠️ `uncommitted_rows` **不是布尔**：布尔到不了结果列表，也无法说清「还差几行」。
    """

    def __init__(self, keys: tuple, uncommitted_rows: int, vectors: dict) -> None:
        self._keys = keys
        #: 本批已追加、还没提交的行数（口径见 `MultiModelStore._read_state()`）。
        self.uncommitted_rows = uncommitted_rows
        self._vectors = vectors

    def keys(self) -> tuple:
        """可见的实体的身份（`tuple[EntityKey, ...]`，按 `(kind, str(src_id))` 稳定排序）。"""
        return self._keys

    def vectors(self) -> dict:
        """可见的向量行：`EntityKey → 行号`（**防御性副本**：调用方原地改它改不到这个读数、也改不到库里任何缓存；只保证快照不被改）。"""
        return dict(self._vectors)


class _ReadAtView:
    """`read_at(seq)` 返回的**只读视图**（只做引擎层）。

    ## 四个取数口

    * `get_row(key)`：扫段按 `PK_COLUMN` 匹配，**用 `read_raw` 取字节**（绕过墓碑，死行照样读得出来），**先按 `_visible_at` 筛、只对可见行解析**；
    * `get_vector(key)`：`vectors.ids` 里该 key 的记录**按行序**逐条按同一个谓词筛；
    * `all_keys()`：遍历提交点里出现过的 `<kind>.rows`，返回**可见**身份（有序元组）；
    * `all_rows(kind)`：`AS OF seq` 的**整表读**——一趟扫完，形状与顺序都与 `MultiModelStore.all_rows(kind)` 相同。

    `all_rows(kind)` **不是**为了多一个便利方法才加的：没有它，「在某一版上整表读」只能逐行 `get_row`，而 `get_row` 是**从新往旧的反向线性扫** ⇒ 全表是 O(N²)（真库 1756 行实测 10.9 s，而 `all_rows` 43 ms）。它是「按版本交付」的前提，不是性能优化。

    ## 为什么不能走 `_row_ids_of` / `get_row`

    `delete_many` 在提交之后会 `_unindex_row()`：主键索引里**指向被删行的那一条被下掉了**。而 `AS OF 1` 要读的正是那一行 ⇒ 走索引等于「墓碑一提交，历史就读不到」（spec-1 §5：死行的字节永在）。所以两处都按段扫。

    ## 只碰**已提交**的字节，且**只开已存在的段**

    行的两个口共用 `_segment()`（`create=False`，绝不 unlink 同名 `.del`），而且**每个 kind 的段句柄只开一次**、由 store 负责关——否则同一视图连查 N 行就是 N 次重开 + `_scan()`。段里超出提交点的字节属于**还没提交**的那一笔：本视图按提交点里的字节长度切掉它们 ⇒ `seq == head` 时**不需要「复用默认读」**（那条捷径会在事务进行中看见本批）。向量的口走 `_committed_vector_records()` / `vector_dead_records()`——两者读的都是提交点那一段，而且都**不建文件**。

    ## 同一身份出现两条可见记录时

    「同一身份在任一 `s` 至多一条记录可见」是**写路径的保证**（同一笔里旧行死的 `seq` 等于新行生的 `seq`）；出现两条**只可能来自损坏**。那时：`get_row()` 取**最新**那一行；`all_keys()` **只出现一次**；`get_vector()` 同样取行序**靠后**那一条。本视图不把这种状态升级成 `Corrupt`（它是「多看到一行」，不是「分不出它生在哪一版」）。

    ## `s = 0` 没有特例

    谓词天然把 `born_seq > 0` 的新行全滤掉 ⇒ 新库上 `AS OF 0` 是**空的**；有回填行（`born_seq == 0`）的库才是「迁移快照」。⚠️ `AS OF 0 == 默认读` 这条**完整**判据要等「有回填行的库」⇒ 本 Task **BLOCKED**，不为了让它绿去把 `born_seq > 0` 的行算进 `s = 0`。
    """

    def __init__(self, store, seq: int) -> None:
        self._store = store
        #: 这个视图回答的时刻（`0 <= seq <= store.head`，构造前已校验）。
        self.seq = seq

    # ------------------------------------------------- 取数口共用的"只开已存在的段"

    def _segment(self, kind: str) -> RowSegment | None:
        """`kind` 的段（**`create=False`**；没有段 ⇒ `None`）。**每个 kind 只开一次**。

        句柄归 store：视图可能活很多次调用，而 `get_row` 每次重开段 + `_scan()` 会让 AS OF 查询 O(N) 重复扫。借用 store 的段是安全的：本视图按提交点切行数，未提交的行进不了任何取数口。
        """
        return self._store._row_segment_for_as_of(kind)

    def _committed_rows_of(self, kind: str, segment: RowSegment) -> int:
        """段里**已提交**的行数（按提交点里 `<kind>.rows` 的**字节长度**切出来）。

        唯一实现在 store 的 `_committed_rows_of()`：两处各写一个循环的话，「截到哪一行」迟早会漂。`want` 缺键给 0（不是 `None`——`None` 在本仓读法里常表示读整份文件）。
        """
        return self._store._committed_rows_of(kind, segment)

    # ------------------------------------------------- 三个取数口

    def get_row(self, key) -> dict | None:
        """`AS OF seq` 时这个身份的那一行；那一刻它还没出生 / 已经死了 ⇒ `None`。

        **可见性先判、解析后做**：死行只贡献一次 `death_seq_of()`，不必为它逐行 `json.loads`。born 序号走 **store 级缓存表**，**不逐行调 `row_born_seq()`**——后者每次是 O(版本记录数)，逐行调就是 O(N × R)。

        `kind` 的行段文件不在（提交点说有过、盘上没了）⇒ **`Corrupt`**（与 `read_committed()` / `get_row()` 同一份形状门）：读不到就不能编，「那个时刻没有这个实体」与「已提交的行丢了」是两件事。
        """
        key = _require_entity_key(key, where="read_at(...).get_row")
        store = self._store
        store._columns_of(key.kind)
        segment = self._segment(key.kind)
        # **形状门与另外两个读口同一份实现**：提交点说有过行、盘上读不到 ⇒ `Corrupt`，不是 `None`——返回 `None` 会让
        # 「已提交的行丢了」看起来像「那一刻它不存在」。
        store._check_row_segment_shape(
            key.kind, segment, where="read_at(...).get_row")
        if segment is None:
            return None
        born = store._born_seq_table_for_as_of(key.kind)
        path_name = (store.path / f"{key.kind}{ROW_SUFFIX}").name
        # 从新到旧扫：同一身份在任一 `s` 至多一行可见（见类 docstring），
        # 从新往旧只是让"最新那一版"先被找到（与 `get_row` 的 reversed 同向）。
        for row_id in range(self._committed_rows_of(key.kind, segment) - 1, -1, -1):
            born_seq = born.get(row_id)
            if born_seq is None:
                raise Corrupt(
                    f"CORRUPT：{key.kind} 的第 {row_id} 行没有任何版本区间覆盖"
                    f"（{VERSIONS_LOG} 与行段不一致）——`AS OF` 分不出它生在哪一版，"
                    f"当它『从未出生』会让一条已提交的行在任何时刻都看不见")
            if not _visible_at(born_seq, segment.death_seq_of(row_id), self.seq):
                continue
            row = _row_payload_from_blob(segment.read_raw(row_id),
                                         path_name=path_name, row_id=row_id)
            if row.get(PK_COLUMN) == key.src_id:
                return row
        return None

    def get_vector(self, key) -> list | None:
        """`AS OF seq` 时这个身份的向量；那一刻它还没出生 / 已经死了 ⇒ `None`。"""
        key = _require_entity_key(key, where="read_at(...).get_vector")
        if not key.has_vector:
            raise ValueError(
                f"{key.kind} 不可向量化（`identity.VECTORIZABLE`）——它没有向量可取")
        store = self._store
        dead: dict[int, int] = {record.row: record.dead_seq
                                for record in store.vector_dead_records()}
        wanted = (key.kind, _sort_key(key.src_id))
        visible_row = None
        for row, item in enumerate(store._committed_vector_records()):
            if (item["kind"], _sort_key(item["src_id"])) != wanted:
                continue
            if _visible_at(item["born_seq"], dead.get(row), self.seq):
                visible_row = row
        if visible_row is None:
            return None
        return store._vector_at_row(visible_row)

    def all_keys(self) -> tuple:
        """`AS OF seq` 时**可见**的全部身份（`tuple[EntityKey, ...]`，按 `as_tuple()` 排序）。

        遍历范围是**提交点里出现过的 `<kind>.rows`**（不是「schema 里全部 kind」）：没写过行的 kind 没有段，去开它只会建出空段。提交点说有的段在盘上没了（或比提交点短）⇒ **`Corrupt`**（与其它读口同一份形状门）——静默跳过会让「提交过的行丢了」表现为「那个时刻什么都没有」。

        **去重**：同一身份有多行同时可见（只可能来自损坏）时只出现一次——这个口的语义是「那个时刻存在过哪些实体」。
        """
        store = self._store
        out: list[EntityKey] = []
        for name in sorted(store._committed.lengths):
            if not name.endswith(ROW_SUFFIX):
                continue
            kind = name[: -len(ROW_SUFFIX)]
            if kind not in store._columns:
                continue            # 盘上有非行形态的 `<名字>.rows`：不是本口的范围
            segment = self._segment(kind)
            # **形状门**（与 `read_committed()` / `get_row()` 同一份实现）：整份缺或比提交点短 ⇒ `Corrupt`。这条口原先在两个
            # `None` 分支上「跳过」，于是「提交过的行丢了」表现为「那个时刻什么都没有」——一个静默的错答案。
            store._check_row_segment_shape(
                kind, segment, where="read_at(...).all_keys()")
            if segment is None:
                continue            # 提交点说有、盘上没了：形状门已经报过了（不可达）
            # 与 `temporality_gaps()` **共用同一份**展开（上界 + 查重都在那里），
            # 而且**每 kind 只算一次**（store 级缓存，随提交点失效）。
            born = store._born_seq_table_for_as_of(kind)
            path_name = (store.path / f"{kind}{ROW_SUFFIX}").name
            for row_id in range(self._committed_rows_of(kind, segment)):
                if row_id not in born:
                    raise Corrupt(
                        f"CORRUPT：{kind} 的第 {row_id} 行没有任何版本区间覆盖"
                        f"（{VERSIONS_LOG} 与行段不一致）——`AS OF` 分不出它生在哪"
                        f"一版，当它『从未出生』会让一条已提交的行在任何时刻都看不见")
                if not _visible_at(born[row_id],
                                   segment.death_seq_of(row_id), self.seq):
                    continue
                row = _row_payload_from_blob(segment.read_raw(row_id),
                                             path_name=path_name, row_id=row_id)
                src_id = row.get(PK_COLUMN)
                if src_id is None:
                    raise Corrupt(
                        f"CORRUPT：{path_name} 第 {row_id} 行没有 {PK_COLUMN}——"
                        f"行段里每一行都带着身份，缺它就不是这个格式的行")
                out.append(EntityKey(kind, src_id))
        return tuple(sorted(set(out), key=lambda key: key.as_tuple()))

    def all_rows(self, kind) -> list:
        """`AS OF seq` 的**整表读**：`[(EntityKey, 行), …]`，一趟扫完。

        ## 与 `MultiModelStore.all_rows(kind)` 的关系（这是它的正确性来源）

        同名、同形状、**同顺序**（行号序，不是 `src_id` 序），同样跳过墓碑行。差别只在可见性：那个看**当前提交点**，这里看 `self.seq`——**看不见 `seq` 之后出生的行、看得见 `seq` 之后死掉的行**（`_visible_at` 那一条谓词，全仓唯一实现）。

        所以判据是**同源对拍**，不是另写一份期望值：`read_at(head).all_rows(kind)` 与 `store.all_rows(kind)` 在「没有后续提交」时**逐行逐列相等**；`seq < head` 时与「逐行 `get_row` 过滤活行」相等。

        ## 为什么不能拿 `get_row` 循环拼

        `get_row` 是**从最后一行往回**逐行扫、找到匹配才返回 ⇒ 单次是 O(该类行数)，用 N 次就是 O(N²)（真库 1756 行实测 **10,875 ms**，而同一批 `all_rows` **43 ms**）。这里是一趟顺序扫：每行一次 `death_seq_of`，只对可见行做 `read_raw` + `json.loads`——与 `all_keys()` 走的是**同一套**段句柄、born 表与形状门。

        ## 两条与 `get_row` 刻意不同的地方

        1. **同一身份有多行同时可见时，每行都返回**：本口回答的是「这一版的行段里有哪些行」，而 `get_row` 回答的是「这个身份那一行」。按身份去重会让「这个口与全表扫逐行相等」这条判据失真；
        2. 行的顺序是**行号序**（`get_row` 没有顺序可言）。

        ## 边界

        * 提交点里**没有**这个 kind 的 `<kind>.rows` ⇒ `[]`；**不会**顺手建一个空段；
        * 提交点说有、盘上整份没了或比提交点短 ⇒ **`Corrupt`**（形状门只有一份实现）：读不到就不能编；
        * 行里没有 `PK_COLUMN` ⇒ `Corrupt`（身份在每一行里）。
        """
        name = _coerce_kind(kind).value
        store = self._store
        store._columns_of(name)
        segment = self._segment(name)
        # **形状门与另外三个口同一份实现**（F1）：整份缺或比提交点短 ⇒ `Corrupt`。
        store._check_row_segment_shape(
            name, segment, where="read_at(...).all_rows()")
        if segment is None:
            return []               # 提交点里没有这个 kind 的段：那一版确实一行都没有
        born = store._born_seq_table_for_as_of(name)
        path_name = (store.path / f"{name}{ROW_SUFFIX}").name
        out: list = []
        for row_id in range(self._committed_rows_of(name, segment)):
            born_seq = born.get(row_id)
            if born_seq is None:
                raise Corrupt(
                    f"CORRUPT：{name} 的第 {row_id} 行没有任何版本区间覆盖"
                    f"（{VERSIONS_LOG} 与行段不一致）——`AS OF` 分不出它生在哪一版，"
                    f"当它『从未出生』会让一条已提交的行在任何时刻都看不见")
            if not _visible_at(born_seq, segment.death_seq_of(row_id), self.seq):
                continue
            row = _row_payload_from_blob(segment.read_raw(row_id),
                                         path_name=path_name, row_id=row_id)
            src_id = row.get(PK_COLUMN)
            if src_id is None:
                raise Corrupt(
                    f"CORRUPT：{path_name} 第 {row_id} 行没有 {PK_COLUMN}——"
                    f"行段里每一行都带着身份，缺它就不是这个格式的行")
            out.append((EntityKey(name, src_id), row))
        return out


# ============================================================================
# I-MODEL：投影、缺口与报告
# ============================================================================

#: 内置的行投影的名字（spec §5.2）。
ROW_PROJECTION = "row"
#: 向量投影的名字——**写过第一条向量之后**才接上：它就从 `unverified` 里消失（在那之前它是实话：「这个库还没有向量投影」）。
VECTOR_PROJECTION = "vector"
#: 图投影的名字（spec §5.3）。
GRAPH_PROJECTION = "graph"
#: `EntityKey ↔ i64 node_id` 那张映射段的名字（spec §5.3.1）。
NODE_PROJECTION = "node"

#: `unverified` 里每个名字为什么今天验不了——**报告里要印出来**：不印的话，「验不了」与「验过了、没问题」在读数上长得一模一样。
_UNVERIFIED_REASON: dict[str, str] = {
    VECTOR_PROJECTION: "没有向量投影的提供者：这个库还没有一条向量（`put()` 写过第一条"
                       "向量之后，向量投影就由本模块自己接上，见 spec §5.1）",
    GRAPH_PROJECTION: "没有图投影的提供者：这个库还没有边段（`put_edge()` 之后由本模块"
                      "自己接上，spec §5.3）",
    NODE_PROJECTION: "没有 nodes 映射段（EntityKey ↔ i64 node_id，spec §5.3.1）："
                     "边记录的端点是 i64，回不到 EntityKey，逐条实体级的图投影验不了；"
                     "接上来的图段用的是**别人的**节点号空间，本库的映射量不了它",
}


#: 空的 `src_id` 集合（只读、共享）。`_assemble_parallel_report` 拿它当"这个 kind 一个键
#: 都没有"的缺省值：共享同一份不可变对象，免得每处 `.get(kind, set())` 都新建一个。
_EMPTY_IDS: frozenset = frozenset()


def _index_reading_line(kind: str, column: str, entries: int, wanted: int) -> str | None:
    """一条派生结构读数；**对得上 ⇒ `None`**（不报）。

    `_index_readings`（串行）与 `_parallel_index_readings`（并行）**共用这一处**：措辞分
    两份实现时，"哪个数在句子里的哪一边"迟早会分叉，而分叉的表现是同一份库两条路报出
    两句不同的话——这条读数的用处正是"能贴出来给人看"。
    """
    if entries == wanted:
        return None
    return (f"{kind}.{column}: 索引里有 {entries} 条条目、行段里有 {wanted} 行"
            f"这一列有值——派生结构与事实来源对不上")


def expected_projections(kind) -> tuple[str, ...]:
    """这个 kind 的实体**该有**哪些投影（spec §6 的 I-MODEL），由 `identity` 的两个注册表推出来，不在这里重抄一遍：有关系形态（`HAS_ROW`）⇒ 行投影；可向量化（`VECTORIZABLE`）⇒ 向量投影；两个都不是（`follow`）⇒ 图投影。

    **`node` 不在表里**：一个实体「出现在图里」才有节点号，而「出现在图里」要读那张映射段。所以它由 `MultiModelStore._unverified` 显式报成「未验」，而不是在这里凭空要求每一条实体都有节点号。
    """
    resolved = _coerce_kind(kind)
    names: list[str] = []
    if resolved in HAS_ROW:
        names.append(ROW_PROJECTION)
    if resolved in VECTORIZABLE:
        names.append(VECTOR_PROJECTION)
    if not names:
        names.append(GRAPH_PROJECTION)
    return tuple(names)


@dataclass(frozen=True)
class Gap:
    """一条实体缺了哪些投影。**报告的最小单位是"哪一条、缺哪个"**，不是"不一致"。"""

    key: EntityKey
    missing: tuple[str, ...]        # "row" / "vector" / "graph" / "index:<列>"

    def __str__(self) -> str:
        return f"{self.key.kind}:{self.key.src_id} 缺 {', '.join(self.missing)}"


@dataclass(frozen=True)
class VerifyReport:
    """`verify()` 的读数。三个部分缺一不可：`gaps`（实体级的缺口，指名道姓）、`structural`（派生结构与事实来源的对拍读数）、`unverified`（这个库该验、但今天没有投影可验的名字）。

    `ok` 只管「验过的那些没有缺口」；`fully_verified` 还要求「没有该验而未验的」。把两者分开是刻意的：`ok` 为真而 `fully_verified` 为假，意思是**「我没发现问题，但我没有全验」**——这两句话在生产里必须分得开。
    """

    gaps: tuple[Gap, ...] = ()
    unverified: tuple[str, ...] = ()
    structural: tuple[str, ...] = ()
    #: 这次验了多少条实体（正面读数：一个"什么都不看"的校验在这里是 0）。
    checked: int = 0
    #: 每个投影里有多少条键（正面读数：全都 0 说明没有任何投影真的答过话）。
    projections: tuple[tuple[str, int], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.gaps and not self.structural

    @property
    def fully_verified(self) -> bool:
        return self.ok and not self.unverified

    def hits(self, name: str) -> int:
        """这个投影里有几条键（没接过的投影 ⇒ 0）。"""
        return dict(self.projections).get(name, 0)

    def __str__(self) -> str:
        head = (f"I-MODEL：验了 {self.checked} 条实体；"
                f"投影命中 {', '.join(f'{n}={c}' for n, c in self.projections) or '（无）'}")
        if self.gaps:
            shown = "\n".join(f"  {gap}" for gap in self.gaps[:20])
            more = f"\n  …另有 {len(self.gaps) - 20} 条" if len(self.gaps) > 20 else ""
            head = f"{head}\n{len(self.gaps)} 条实体缺投影：\n{shown}{more}"
        else:
            head = f"{head}\n没有实体缺投影"
        for line in self.structural:
            head = f"{head}\n派生结构对不上：{line}"
        for name in self.unverified:
            head = (f"{head}\n未验：{name}——"
                    f"{_UNVERIFIED_REASON.get(name, '没有提供者')}")
        return head


class Projection:
    """一个投影要回答的四件事。**鸭子类型**：不要求继承，但四个名字都得在。

    这是**校验侧协议**——投影的读写布局是 `put()` 的事，而「怎么被校验」是这里的事。实现方一律**读事实来源**：`keys()` / `contains()` 去查自己那一份真实数据，不要从别的投影推——从别人推的话，「这份投影没落」这件事就观测不到了。
    """

    #: 报告里印出来的名字（`"row"` / `"vector"` / …）。
    name: str = ""

    def kinds(self) -> frozenset[str]:
        """它认得哪些 kind 的实体（只有这些 kind 的键会被它回答）。"""
        raise NotImplementedError

    def keys(self) -> set[EntityKey]:
        """它里面**全部**键（`verify()` 不带 key 时取并集用）。"""
        raise NotImplementedError

    def contains(self, key: EntityKey) -> bool:
        """这条键在不在它里面（`verify(key)` 单条校验用）。"""
        raise NotImplementedError


def _check_projection(projection) -> None:
    """接投影时的形状校验。**`is not None` 先于类型校验**（仓库规矩第 2 条）。"""
    if projection is None:
        raise ValueError(
            "投影不能是 None——`verify()` 会把它当成『这一份投影一份都不缺』")
    name = getattr(projection, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError(
            f"投影的 name 必须是非空字符串，收到 {type(name).__name__}：{name!r}"
            f"（报告里印的就是它，空的或不是字符串就没法指出是哪一份）")
    for method in ("kinds", "keys", "contains"):
        if not callable(getattr(projection, method, None)):
            raise ValueError(
                f"投影 {name!r} 没有 {method}()——_check_projection 是**鸭子类型**，"
                f"四个名字（name/kinds/keys/contains）缺一个都不行")


class RowProjection(Projection):
    """内置的行投影：**行段里活着的那些行**（事实来源，不读任何索引）。

    它拿的是 `verify()` 那一次扫出来的快照：在同一个 `verify()` 里两份答案必须同源，否则会出现「行投影说有、派生结构那层却拿着另一份行」这种自己跟自己对不上的报告。
    """

    name = ROW_PROJECTION

    def __init__(self, live: dict[EntityKey, list[dict]], kinds) -> None:
        self._live = live
        # **认哪些 kind 看 schema，不看「有没有行」**：一个还没有任何行的 kind 也有行投影（只是空的），
        # 把它报成「没有提供者」会让 `unverified` 凭空多出一个名字。
        self._kinds = frozenset(kinds)

    def kinds(self) -> frozenset[str]:
        return self._kinds

    def keys(self) -> set[EntityKey]:
        return set(self._live)

    def contains(self, key: EntityKey) -> bool:
        return key in self._live


class VectorProjection(Projection):
    """**本库自己的**向量投影：`vectors.seg` + `vectors.ids`。

    它读的是**盘上那份身份表**（以及「哪些行已经记死」），不读任何内存里的集合：删掉一行就少一条键——「这条实体没有向量投影」与「校验没看」因此分得开。

    接上它的时机由 `MultiModelStore._sync_providers` 唯一决定：写过第一条向量之后。在那之前它是 `unverified` 里那个 `vector`——**那时候那两个字是实话**。

    **`contains` 只回答「向量投影里有没有这一行」（事实）**，不回答「这条实体该不该有」（规范）。「没有文本的实体**不欠**向量投影」那一格在 `verify()` 里放行（见 `_nothing_to_vectorize`）——两件事分开写，是因为混起来之后，「有文本、却没算向量」的实体会被当成「没有文本」**静默放行**，而那正是这条不变量唯一要抓的东西。
    """

    name = VECTOR_PROJECTION

    def __init__(self, store) -> None:
        self._store = store

    def kinds(self) -> frozenset[str]:
        return frozenset(kind.value for kind in VECTORIZABLE)

    def keys(self) -> set[EntityKey]:
        return set(self._store.vector_live_rows())

    def contains(self, key: EntityKey) -> bool:
        return key in self._store.vector_live_rows()


class GraphProjection(Projection):
    """**本库自己的**图投影：边段里的那些边**就是** `follow` 实体。

    `keys()` 从边段 + `nodes` 映射段拼出 `EntityKey('follow', (起点, 终点))`——两处缺一处这条边就读不出来。所以「映射段缺了半个」不会静默：`_edge_readings()` 会把那一条边指出来。
    """

    name = GRAPH_PROJECTION

    def __init__(self, store) -> None:
        self._store = store

    def kinds(self) -> frozenset[str]:
        return frozenset({"follow"})

    def _keys(self, records: dict | None = None) -> set:
        mapping = self._store._node_map().reverse
        if records is None:
            records = self._store._edge_snapshot()
        found = set()
        for edges in records.values():
            for edge in edges:
                if edge.src not in mapping or edge.dst not in mapping:
                    continue                      # 端点没有节点号 ⇒ 这条边回不到身份
                found.add(EntityKey("follow", (mapping[edge.src].src_id,
                                               mapping[edge.dst].src_id)))
        return found

    def keys(self) -> set:
        return self._keys()

    def keys_over(self, records: dict) -> set:
        """与 `keys()` **同一份判据**，只是边记录由调用方给。

        `verify()` 里这份记录还要给 `_edge_readings()` 用，而 `edge_records()` 是逐条读盘的
        （真库 152,601 条边 2.2 s）⇒ 两条读数共用一次解析，逐条结果不变。
        """
        return self._keys(records)

    def contains(self, key: EntityKey) -> bool:
        return key in self._keys()


@dataclass(frozen=True)
class _NodeMap:
    """`nodes.map` 的两张表 + **形状上的问题**（读出来但不抛，见 `MultiModelStore._node_map`）。"""

    forward: dict
    reverse: dict
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class _IndexSnapshot:
    """一次 `verify()` 用的**派生结构快照**（`MultiModelStore._index_snapshot` 建）。
    * `entries`：`{kind: {列: {索引键: [行号, …]} | None}}`——`None` 是「这棵索引文件不在」，
      与「在、但一条都没扫到」（空 dict）**必须分得开**：前者报 `index:<列>`，后者是「这一列没有值」。
    * `alive`：`{(kind, 行号): 载荷}`——行段里活着的行（`_row_at()` 返回非空的那些），
      形状就是 `_index_covers` 的 `cache` 要的那把键。

    两张表都是**只读快照**，只活在这一次调用里：它们是 `verify()` 对拍用的那一份答案，不是库上的状态。
    """

    entries: dict
    alive: dict


class _SnapshotProjection(Projection):
    """一次 `verify()` 里用的**只读投影视图**：键集已经算好，`keys()` 是查表。

    为什么要这一层：`verify()` 对同一个投影的键集要问**两遍**（一次为并集、一次为每个投影的成员集），
    而图投影的 `keys()` 得逐条读边段（`edge_records()`，真库 152,601 条边 1.5 s）。两遍读同一批字节是白花；
    这里把**同一份判据**（`GraphProjection.keys_over(edges)`）算出来的那一份集合交给这两遍。

    **它不是缓存**：只活在这一次 `verify()` 里，函数返回之后没有任何人拿着它（下一次调用重新算，
    所以「提交点变了」不可能读到上一份）。`name` / `kinds()` / `keys()` / `contains` 四个名字与
    任何投影同一套协议——`verify()` 只用到前三个。
    """

    def __init__(self, name: str, kinds: frozenset, keys: set) -> None:
        self.name = name
        self._known_kinds = kinds
        self._keys = keys

    def kinds(self) -> frozenset:
        return self._known_kinds

    def keys(self) -> set:
        return self._keys

    def contains(self, key: EntityKey) -> bool:
        return key in self._keys


@dataclass
class _Committed:
    """**提交点**的内容：每个追加式投影文件已提交的**字节长度**，外加跟着一起换的几张表。

    ## 为什么是「字节长度」而不是「行数」

    读取入口 = 「提交点里说有的那些字节」。按字节切的话，切出来的**一定**是一条完整记录：提交点指向半条记录的话，读侧会解出一个语法正确、数值全错的东西。行数做不到这一点——它是一个独立的、可能与事实不符的数字。

    ## 两张小表为什么在这里

    它们都是「这一次提交改变了什么」的一部分，必须在**同一个 `os.replace`** 里换上去：`vector_dim`（第一条向量定的维度）、`nodes_next`（下一个节点号，**分配后永不变**，所以必须与 `nodes.map` 那几行在同一个提交里落）。

    ## 第三张表搬走了：死行表去 `vector_dead.log`

    v1 的提交点里有一个 `vector_dead` 数组。它现在是一份**追加式投影文件**：20 B `<IQQ>`、没有文件头、进 `lengths`。理由：只记「死在哪个 `seq`」挡不住「**生在 `s` 之后**」——`(born_seq, dead_seq)` 两个方向都在，`AS OF s` 才成立。

    搬走的后果是「新段」与「旧键」必须**同一笔提交**：先删键、段还没建 ⇒ 死行无处可查 ⇒ 同一个身份留下两行**活的**向量行；反过来先建段、不删键 ⇒ 两份真值同时写、谁算数没有裁定。所以 `_commit_atomically()` 那一笔里两者一起换，而 `from_payload()` **读到该键就忽略**。

    ## 两个 `seq` 读数也在同一份提交点里

    `next_seq` / `head` 与上面那几张表同生共死：一次提交用掉一个号，那么「这一笔算数」与「这个号算数」必须是**同一次 `os.replace`**——分开记的话，崩在中间会留下「字节提交了、号没前进」的库，下一次写**重发同一个 seq**，而两批行会自称同一个版本。

    ## `committed_rows` / `source_commit_seq`

    这两个读数同样在**同一次 `os.replace`** 里换上去，但缺省口径与 `next_seq` / `head` **相反**：`committed_rows` 是**纯派生** ⇒ 缺键**补 0**，多出来的 kind ⇒ **报错**；`lengths` / `next_seq` / `head` / `source_commit_seq` 缺了**必须报错**：补默认值会让已提交的号发回 1（撞号）、让「由哪一版重建而来」静默变回 0，或者（最坏）把缺失的 `lengths` 读成「一个字节都没提交」⇒ `_recover` 把整库截成 0。

    `source_commit_seq` **不是当前 `head`**：它只在建库（`0`）与**全库重建完成后**（当时的 `head`）写，**不逐提交更新**。所以 `mark_rebuilt()` 只换这一格，不推进 `next_seq` / `head`——重建不是一次提交。
    """

    lengths: dict = field(default_factory=dict)
    vector_dim: int | None = None
    nodes_next: int = 0
    #: 下一个要分配的**提交号**（从 1 起；`0` 只留给迁移基线）。**只在提交点里前进**：已提交的号永不重用，
    #: 未提交的分配在回滚时作废。这两个默认值**只服务内存里的空构造**（第一次 `create()` 之前那份）；读盘路径
    #: 必须从提交点里读——`.get(..., 1)` 会把号发回 1，静默撞号。
    next_seq: int = 1
    #: **已提交的最大 `seq`**（spec-1 §3.2 ②c）。空库（还没有任何提交）⇒ `0`。
    #: **只从提交点读，不用 `next_seq - 1` 反推**：**本模块写出的**状态恒差 1，但
    #: **外来的或未来的**库可能有空洞（spec-1 §6.1 允许 `head < next_seq - 1`）。
    head: int = 0
    #: 每个**有行段的 kind** 已提交的**版本行总数**（是**全部**版本行，不是「与尾行对拍」）。键集恒为
    #: `identity.HAS_ROW` 那 **6** 个（**不含 `follow`**）。**空构造**是空字典，`create()` 会种上六个 0；
    #: 读盘路径缺键**补 0**（它是纯派生）。
    committed_rows: dict = field(default_factory=dict)
    #: **这个库由哪一版重建而来**：建库写 `0`，全库重建完成后写当时的 `head`。**不逐提交更新**——它不是「当前 head」。
    source_commit_seq: int = 0

    def to_payload(self) -> dict:
        return {"format_version": COMMIT_FORMAT,
                "lengths": dict(sorted((str(name), int(size))
                                       for name, size in self.lengths.items())),
                "vector_dim": self.vector_dim,
                "nodes_next": self.nodes_next,
                "next_seq": self.next_seq,
                "head": self.head,
                # **按键排序**（照 `lengths` 的样子）：不排序的话「批 vs 逐条」或「插入序不同」的两份提交点会有不同字节。
                "committed_rows": {str(kind): int(rows)
                                   for kind, rows in sorted(self.committed_rows.items())},
                "source_commit_seq": self.source_commit_seq}

    @classmethod
    def from_payload(cls, payload, *, where: str) -> "_Committed":
        """读回提交点。**形状不对当场报错，不猜**：猜错的代价是「提交点指向错误的字节」。

        ## `vector_dead` 这个老键：容忍的是**夹具**，不是**真实 v1 库**

        ⚠️ `format_version: 1` 的库在上面那道版本门就被 `UnsupportedFormat` 整体拒开了 ⇒ 本函数里那行 `payload.get('vector_dead', [])` 对**真实 v1 库根本执行不到**。它容忍的是另一种形态：**手写的 v2 夹具仍然带着老键**——读到就**当空集忽略**，不报错。

        这样做的**代价**：若有人把 v2 夹具的老键写成**非空**，那些死向量会**静默复活**（数组一律不参与死集计算，死集只来自 `vector_dead.log`）。所以**不要**为了「兼容」而补写这个键。把老数组折进死行表的「转段」入口归后续 plan：本 Task **不做迁移** ⇒ 这一格的迁移能力是 **BLOCKED**。

        ## 过渡窗口已经**关闭**（`COMMIT_FORMAT` 翻到 2）

        pre-T-d 的代码打开新库时会 `payload.get('vector_dead', [])` 得到**空** ⇒ 被换掉的向量**静默复活**。本 Task 把 `COMMIT_FORMAT` 翻到 **2**，旧代码于是在上面那道版本门拿到 `UnsupportedFormat`（拒绝打开），窗口关闭。⚠️ 这个验证**在仓库内没有用例**（它需要旧代码，做不到）⇒ 不假装有判据。

        ⚠️ 也**不要**为了「让窗口看起来消失」而补写 `"vector_dead": []`：那会让旧代码读到一个**合法形状的空死集**并继续复活，代价相同而症状更隐蔽。

        ## 检查次序（钉死）

        **版本门 → `lengths` 的 `_check_count` → `next_seq`/`head` 的存在性 → `committed_rows` 的 kind 范围**。次序反了的话，「v1 的坏提交点」那条用例会红在 `lengths` 上而不是版本上。
        """
        if not isinstance(payload, dict):
            raise ValueError(f"提交点必须是一个对象，收到 {type(payload).__name__}（{where}）")
        version = payload.get("format_version")
        if version != COMMIT_FORMAT:
            # **不认识的版本是「不支持的格式」，不是「一条坏记录」**：前者只能重建，后者改一条就行——处理代价差着整库。
            # 消息里保留「格式版本不认识」（既有用例的判据）与 `UNSUPPORTED_FORMAT` + 重建命令。
            raise UnsupportedFormat(
                f"提交点的格式版本不认识：{version!r}（只认 {COMMIT_FORMAT}）——"
                f"按『大概差不多』读下去的后果是提交点指向错误的字节（{where}）。"
                + _rebuild_hint())
        lengths = payload.get("lengths", {})
        if not isinstance(lengths, dict):
            raise ValueError(f"提交点的 lengths 必须是一个对象，收到 {type(lengths).__name__}（{where}）")
        checked: dict[str, int] = {}
        for name, size in lengths.items():
            if not isinstance(name, str) or not name:
                raise ValueError(f"提交点里的文件名必须是非空字符串，收到 {name!r}（{where}）")
            checked[name] = _check_count(size, where=f"提交点里 {name} 的长度")
        dim = payload.get("vector_dim")
        if dim is not None:
            dim = _check_count(dim, where="提交点里的 vector_dim")
            if dim < 1:
                raise ValueError(f"提交点里的 vector_dim 至少为 1，收到 {dim}（{where}）")
        # **`vector_dead` 这个老键：只为手写夹具容忍，内容一律忽略**。⚠️ `format_version: 1` 的库在版本门就被拒开 ⇒ 这一行
        # 对**真实 v1 库不可达**；能走到这里的只有「手写的 v2 夹具仍带老键」。**若**那份夹具的老键写成非空，死向量会静默
        # 复活——这是容忍的代价，所以**不要**为了兼容而补写这个键。**形状校验 ≠ 把它当真**：`isinstance(list)` 只是「老键该有的
        # 数组形状」，非数组是**坏提交点**；校验之后**仍然忽略内容**——折进死集才是「把老数组当真」，与裁定相反。
        dead = payload.get("vector_dead", [])
        if not isinstance(dead, list):
            raise ValueError(
                f"提交点的 vector_dead 必须是一个数组，收到 {type(dead).__name__}"
                f"（{where}）")
        # **走到这里的一定是 v2**（版本门把别的版本整体拒开了）⇒ 这几个键**全部必有**，不做 `if version >= 2` 的分支。
        # ⚠️ **`lengths` 必须在这张表里**：缺**整份** `lengths` 时下面那句 `payload.get('lengths', {})` 会读成「一个字节都没提交」
        # ⇒ `_recover` 把盘上 6 个 tracked 文件**静默截成 0**；`head > 0` 时先截光数据、再报一句误诊的「`commits.log` 里一条记录都没有」。
        missing = [name for name in ("lengths", "next_seq", "head", "committed_rows",
                                     "source_commit_seq") if name not in payload]
        if missing:
            raise ValueError(
                f"提交点里缺 {', '.join(missing)}：本版本的提交点必须记这几个读数——"
                f"按默认值补会把已提交的号发回 1（静默撞号）、把 `source_commit_seq` "
                f"悄悄改回 0，或者（最坏）把缺失的 `lengths` 读成『一个字节都没提交』"
                f"⇒ `_recover` 把盘上每个 tracked 文件截成 0（spec-1 §2.2 的 D-2：已提交的"
                f" seq 永不重用；§13：它不是当前 head）（{where}）")
        next_seq = _check_count(payload.get("next_seq", 1),
                                where="提交点里的 next_seq")
        if next_seq < 1:
            raise ValueError(
                f"提交点里的 next_seq 至少为 1，收到 {next_seq}——`seq = 0` 只留给"
                f"迁移基线（spec-1 §2.2 的 D-2）（{where}）")
        head = _check_count(payload.get("head", 0), where="提交点里的 head")
        if head >= next_seq:
            raise ValueError(
                f"提交点里的 head（{head}）必须小于 next_seq（{next_seq}）：head 是"
                f"**已提交的**最大 seq，next_seq 是下一个要发的号——已提交的号不可能"
                f"还没发出去（spec-1 §3.2 ②c）（{where}）")
        return cls(lengths=checked, vector_dim=dim,
                   nodes_next=_check_count(payload.get("nodes_next", 0),
                                           where="提交点里的 nodes_next"),
                   next_seq=next_seq, head=head,
                   committed_rows=_check_committed_rows(payload.get("committed_rows", {}),
                                                        where=where),
                   source_commit_seq=_check_count(
                       payload.get("source_commit_seq", 0),
                       where="提交点里的 source_commit_seq"))


def graph_gaps(segment, *, label: str | None = None) -> tuple[str, ...]:
    """图模型的两条读数：**每条边恰好一条边记录** + **两份 CSR 与活边逐条相符**。

    判据 1 在这里只可能是**逐条对拍**：`edge_count` 从文件大小算、`edge_records()` 逐条读同一批记录，两者**恒等**——拿它们互相比是一条恒真的断言。真正独立的两份东西是边段与 CSR，所以下面比的是它们。

    只比「条目数相等」不够：把某一条条目从节点 A 挪到节点 B（总数不变）会让任意查询都少一条边而**不报错**——所以逐条比每个节点的边号列表。

    ## 比的是**活边**，不是「全部边记录」

    `rebuild_csr()` 跳过墓碑（死边不进 CSR）。所以封存之后删过边、却没重建 CSR 的那一份**已经过期**：它里面还写着死边。只比「全部记录」的话，两边都含死边 ⇒ 逐条相符 ⇒ 静默；而读路径当时靠 `_csr_stale` 退回扫边段、答案照样对 ⇒ 更没人发现「该重建」。拿 `live_edge_records()` 比，「CSR 里含死边」就变成一条可报的缺口，`rebuild_csr()` 是它的修法。

    **读盘，不读内存**：`GraphSegment` 会把解出来的 CSR 缓存在内存里，而校验要看的是盘上那一份。
    """
    if segment is None:
        raise ValueError("graph_gaps 的 segment 不能是 None（要图段，不是 None）")
    where = label if label is not None else Path(segment.path).name
    if not segment.sealed:
        # 还没封存：CSR 本来就该没有，这不是缺口。
        return ()
    if not segment.has_csr:
        missing = [name for name, path in (("out", segment.out_path), ("in", segment.in_path))
                   if not Path(path).is_file()]
        return (f"{where}: 封存过却缺 {', '.join(missing)} CSR"
                f"（那份派生结构不在盘上，逐条相符这条判据做不了）",)
    records = segment.live_edge_records()
    out: list[str] = []
    for direction, path in (("out", segment.out_path), ("in", segment.in_path)):
        try:
            csr = CSR.from_bytes(Path(path).read_bytes(), where=Path(path).name)
        except (ValueError, OSError) as exc:
            out.append(f"{where}: {direction} CSR 解不开（{exc}）")
            continue
        if csr.n_entries != len(records):
            out.append(f"{where}: {direction} CSR 里有 {csr.n_entries} 条条目、"
                       f"段里有 {len(records)} 条**活边**——CSR 是封存那一刻建的；"
                       f"封存之后删过边就必须 `rebuild_csr()`，否则它指向死边")
        want: dict[int, list[int]] = {}
        for record in records:
            node = record.src if direction == "out" else record.dst
            want.setdefault(node, []).append(record.edge_id)
        got = {node: sorted(csr.of(node)) for node in csr.node_ids}
        want = {node: sorted(ids) for node, ids in want.items()}
        # 「声明了但一条边都没有」的节点在两边的形状不同（边段那边根本没有它的键）：空列表先归一掉，
        # 免得把「没有边」报成「两边对不上」。
        got = {node: ids for node, ids in got.items() if ids}
        want = {node: ids for node, ids in want.items() if ids}
        if got != want:
            only_edge = sorted(set(want) - set(got))
            only_csr = sorted(set(got) - set(want))
            differ = sorted(node for node in set(want) & set(got) if want[node] != got[node])
            detail = []
            if only_edge:
                detail.append(f"只有边段提到的节点 {only_edge[:5]}（CSR 里没有它们）")
            if only_csr:
                detail.append(f"只有 CSR 提到的节点 {only_csr[:5]}")
            if differ:
                node = differ[0]
                detail.append(f"节点 {node}：边段说 {want[node]}、CSR 说 {got[node]}")
            out.append(f"{where}: {direction} CSR 与边段逐条对不上——" + "；".join(detail))
    return tuple(out)

# ============================================================================
# 并行校验的子进程入口
#
# spawn 的子进程按 (模块名, 函数名) 把函数捡回来，所以这两个入口必须**在本模块顶层**、
# 参数与返回值只能是可 pickle 的小东西（dict / list / tuple / 数字 / 字符串）。
# ============================================================================

#: 子进程缓存：`{(path, order): MultiModelStore}`。
#:
#: 一池 6 个进程要分 9 片左右，所以一个子进程常常拿到第二片；而只读开库在大库上要
#: 0.27 s（`versions.log` + `nodes.map` + `vectors.ids` 三个加载点），能省就省。
#: **只读**：`recover="report"`（不取锁、不截尾、不建段）；进程退出时句柄自然释放。
_VERIFY_CHILD_STORES: dict = {}


def _parallel_child_store(path: str, order: int) -> "MultiModelStore":
    """子进程里那个只读句柄（同一进程内复用；进程退出时自然释放）。"""
    cache_key = (path, order)
    store = _VERIFY_CHILD_STORES.get(cache_key)
    if store is None:
        store = MultiModelStore(path, order=order, recover="report")
        _VERIFY_CHILD_STORES[cache_key] = store
    return store


def _verify_task_worker(task: dict) -> dict:
    """**一片**校验（`verify()` 并行路径的子进程入口；切法见 `_verify_via_parallel`）。

    这里不做任何算术、也不写盘：开只读句柄，把活派给同名的那两个 `_verify_*_piece`
    （所以判据只有一份，子进程与父进程用的是同一批函数）。
    """
    store = _parallel_child_store(task["path"], task["order"])
    if task["what"] == "graph":
        return store._verify_graph_piece()
    return store._verify_kind_piece(task["kind"], task["start"], task["end"])
