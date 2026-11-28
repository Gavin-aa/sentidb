"""混合查询层：结构化谓词 × 向量相似度（以及它的两个配套读接口）。

P6 要回答的问题是"检索不只是相似度"：用户真正的问法是"**微博上**、**这三天内**、
属于**这个事件**的、和这句话最像的 10 条"。这就是谓词（结构化条件）与向量（相似度）
的合取，而合取的**求值顺序**会改变结果——这不是实现细节：

* **后过滤（post）**：先按向量取一批候选，再丢掉不满足谓词的。实现简单、对任何后端
  都成立，但谓词选择性一高就会"取回 400 条、全被过滤光、结果为空"：库里的东西明明在，
  用户却看不见。所以 `SentiDB.query` 在它之上加了兜底——候选不足 k 就扩大 oversample
  重试（最多 `_POST_ROUNDS` 轮），仍不足则在结果里如实报告 `exhausted=True`：
  **宁可说"我只有 3 条"，也不假装"库里没有"**。
* **预过滤（pre）**：先按谓词筛出文档集合，再只对这个集合打分。暴力后端上它是
  "掩码命中的行才做点积"：谓词越严算得越少，而且**不会漏召回**。代价是谓词只能落在
  **文档字段**上——`min_score` 是分数谓词，分数要算完才有，所以它在两种模式下都只能
  在打分之后生效（写清楚这一点，免得"pre 应该先过滤 min_score"的直觉让人以为实现错了）。

两条路径在"候选足够多"时必须给出**同一个 top-k**（`tests/test_query.py` 钉住了）。
这不是巧合：它们最终都是"对同一个文档集合、用同一套余弦分数排序"，而分数一致性靠
`normalize_rows` 与 `storage/vector_index.py` 的 `build` 用**逐字相同**的归一化规则
保证（float64 里按行归一化、再降到 float32 常驻）——规则一旦分叉，两条路会在最后
几位上分开，近似并列的名次就可能翻转，"一致"也就退化成"大多数时候一致"。

**IVF 的预过滤是有损的（已知限制）**：倒排索引只扫 nprobe 个桶，谓词只能在"已经扫到
的桶"里生效——桶外那些满足谓词的文档根本没进候选集。暴力后端没有这个问题，因为它的
候选集就是全库。所以 `pre + ivf` 的准确语义是"桶内预过滤"，要精确的谓词 × 向量请用
brute。**墓碑过滤在这条路上同样成立**，而且理由更硬：索引只对存活向量构建（spec §14.4），
被删文档**根本不在任何桶里**——桶外没有它，桶内也没有它。

**墓碑（P7）**：删除只往 `tombstones.log` 追加一条标记，段文件与 doc_id 一动不动，于是
"已删文档"在物理行空间里**依然存在**——预过滤的掩码若按物理行编，它就会被查回来，而
后过滤（走"只含存活向量"的索引）不会。同一句话换个 `filter_mode` 结果不同，两边却都
"看起来正常"。所以两条路都显式收一个**存活掩码** `live`（长度 = `n_docs`，True = 存活），
让它在**判定命中**的那一处一并生效：掩码（`doc_mask`）与候选判定（`passing_candidates`）。
"谁算已删"仍然由调用方（`SentiDB`）从墓碑日志算好传进来，本模块只认这个布尔数组——
与事件别名解析的分工完全一样，见下段。

本模块刻意**不认识**存储层与事件层：谓词编译只依赖文档 dict，事件别名解析由调用方
做完再把**已解析**的存续事件 id 集合传进来。这样"哪条文档算命中"只有一处定义，
后过滤与预过滤不可能各写一套判定。

**谓词语言那条路也照此办理**：`predicate_mask` / `passing_predicate_candidates` 收同一个
已解析集合，把"谓词 × 事件"的合取加在本模块里（`_and_event_membership`）。三个知识各自
留在自己的边界内——`predicate.py` 不认识事件（那是它写明的边界：事件归属是台账解析出来的
派生映射，不是文档字段），调用方也不重新拼一遍判定（那会让"什么算命中"长出第二处定义，
两条路迟早在某个边界上分开），解析别名依旧只有调用方那一层能做。于是"微博上、这三天内、
属于**这个事件**的、和这句话最像的 10 条"这句问法在两条路径上都是**同一个答案**。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

# 过滤模式：post = 先取候选再过滤；pre = 先过滤再打分（取舍见模块文档）
FILTER_MODES = ("post", "pre")

# 后过滤最多把 oversample 翻几轮。4 轮 = 候选量最多放大 8 倍（k*oversample*8）：
# 再往上多半只是把同一批候选重复读一遍，真正的瓶颈已经变成"谓词下就只有这么多"。
_POST_ROUNDS = 4

# 文档（存储层读出来的 dict）与"文档 → 存续事件 id"的取值类型
Doc = dict
EventId = int | None


@dataclass(frozen=True)
class QueryFilters:
    """结构化谓词：平台白名单 / 时间窗 / 事件集合 / 相似度下界（都为 None = 不过滤）。

    为什么 `frozen=True`：它描述的是**一次查询的条件**，不是可变状态。查询层会把它
    编译成掩码与判定函数，中途被改会让"候选数/被过滤数"与实际条件对不上号。

    为什么用元组而不是 list/set：元组可哈希、可比、不会被调用方在查询中途改掉
    （list 可以被原地清空，set 的迭代顺序不确定，两者都会让同一个查询前后不一致）。
    传 list 会被规整成元组，所以 CLI 拼参数时不必操心类型。

    字段语义（彼此是**合取**，即 AND）：
    * `sources`：平台白名单。`None` = 不按来源过滤；`()` = 没有来源能通过（显式拒绝，
      它和 None 不是一回事：一个查询"对所有平台都不过滤"，另一个说"谁也不许过"）；
    * `time_range`：`[lo, hi)` **半开区间**（epoch 秒）。半开是为了"逐日切片不重不漏"：
      `[周一, 周二)` 与 `[周二, 周三)` 恰好拼成两天，闭区间会让边界上的文档被数两次。
      两端允许 `±inf`：**只有 Web** 会只给一端——`since`/`until` 是搜索表单的输入框名
      （`web.py` 的 `_time_range_param` 用无穷补另一端）；CLI 的 `query` 已经没有
      `--since`/`--until` 了，文档级时间条件一律走 `--where`（`timeline` 的同名参数是
      **另一码事**：它问的是事件跨度重叠，不走这里）。用无穷补另一端比再引入一个
      "开区间"类型简单；NaN 一律拒绝——它与任何数比较都是 False，会让窗口**默默**
      吞掉全部文档；
    * `event_ids`：只保留这些事件下的文档，**别名会被解析**到存续事件（由 `SentiDB`
      经 `engine.canonical_event` 完成）。台账里合并过的旧 id 与查询层必须一致，
      否则"按事件下钻"会漏掉那些在合并前入库的文档；
    * `min_score`：相似度下界（**含等号**）。它是分数谓词而不是文档字段谓词，
      所以两种过滤模式下都只能在打分之后生效。
    """

    sources: tuple[str, ...] | None = None
    time_range: tuple[float, float] | None = None
    event_ids: tuple[int, ...] | None = None
    min_score: float | None = None

    def __post_init__(self) -> None:
        # frozen=True 的规整只能走 object.__setattr__；校验放在这里而不是查询时，
        # 是为了让"参数根本不合理"在构造处就报出来（错误离原因最近）
        if self.sources is not None:
            object.__setattr__(self, "sources", _string_tuple(self.sources, "sources"))
        if self.time_range is not None:
            object.__setattr__(self, "time_range", _time_range(self.time_range))
        if self.event_ids is not None:
            object.__setattr__(self, "event_ids", _int_tuple(self.event_ids, "event_ids"))
        if self.min_score is not None:
            object.__setattr__(self, "min_score", _score(self.min_score, "min_score"))


# ---- 谓词编译（post 与 pre 共用同一套判定）----


def compile_doc_predicate(filters: QueryFilters, *, event_ids: frozenset[int] | None,
                          ) -> Callable[[Doc | None, EventId], bool]:
    """把 `QueryFilters` 的**文档级**谓词编译成 `(doc, 存续事件 id) -> bool` 的判定函数。

    为什么要这么一层：后过滤与预过滤必须对"什么算命中"给出完全相同的判定，
    否则"两种模式结果一致"只能靠巧合。判定规则只在这里写一遍，两条路径都调它。

    `event_ids` 必须是**已经过 `canonical_event` 解析**的存续事件 id 集合（调用方拿得到
    引擎，本模块刻意不认识它）：`None` = 不按事件过滤，空集合 = 全不过。`doc` 只在谓词
    真的要用到文档字段时才需要（没有 sources/time_range 时可以传 None，省掉读盘）。
    分数谓词（`min_score`）**不在**这里——道理见模块文档。
    """
    sources = None if filters.sources is None else frozenset(filters.sources)
    window = filters.time_range
    wants_event = event_ids is not None
    wants_doc = sources is not None or window is not None

    if not wants_doc and not wants_event:
        # 空谓词：连 event_of/read_doc 都不必调用（预过滤的全真掩码也走这条快路）
        return lambda doc, event_id: True

    def predicate(doc: Doc | None, event_id: EventId) -> bool:
        if wants_doc:
            if doc is None:
                # 需要文档字段却没给文档 = 调用方漏传，不是"不命中"：
                # 静默返回 False 会让预过滤悄悄筛掉整个库，且看不出哪里错了
                raise ValueError("谓词需要文档字段（sources/time_range），但收到 doc=None")
            if sources is not None and doc["source"] not in sources:
                return False
            if window is not None:
                lo, hi = window
                if not (lo <= float(doc["timestamp"]) < hi):
                    return False
        if wants_event and (event_id is None or event_id not in event_ids):
            # event_id=None（文档不在当前事件树里）对"按事件过滤"就是**不命中**：
            # 树没建时视图为空，此时任何 event_ids 过滤都不该"放行全部"
            return False
        return True

    return predicate


def needs_document_fields(filters: QueryFilters) -> bool:
    """这个谓词需不需要读文档字段（`sources`/`time_range` 需要，事件与分数不需要）。

    单独暴露出来是为了**省 I/O**：预过滤要在全库上编掩码，若谓词只涉及事件或分数，
    就没必要把每条文档都从盘上读一遍——事件归属在内存里，分数要打完分才有。

    它同时是"`filters` 里有没有**文档级谓词**"这个判定的唯一一处定义：`SentiDB.query`
    用它决定 `where` 与 `filters` 到底冲不冲突（只有文档级条件才会与谓词语言"同一个条件
    写两遍"），两处各写一遍 `sources is not None or time_range is not None` 迟早会分叉。
    """
    return filters.sources is not None or filters.time_range is not None


def _and_event_membership(evaluate: Callable[[Doc | None, EventId], bool],
                          event_ids: frozenset[int] | None,
                          ) -> Callable[[Doc | None, EventId], bool]:
    """给**任意**判定函数合取上"事件归属必须在这个集合里"（`event_ids=None` 原样返回）。

    谓词语言里刻意没有 `event`（见 `predicate.py` 的模块文档），所以"谓词 × 事件"的合取
    只能加在这里。它必须与 `compile_doc_predicate` 那条路给出**同一个答案**：同一个事件
    过滤换个入口（`where=` 与 `QueryFilters(event_ids=...)`）若结论不同，两边都"看起来
    正常"，用户只会看到"同一个条件换个写法结果变了"，而没有任何东西会报错。

    语义逐条照抄 `compile_doc_predicate`（那里是事件过滤的**定义处**，不是另发明一套）：
    `None` = 不过滤；**空集合 = 谁也不许过**（调用方把别名集合解析成空集时是这个意思，
    看原始字段就会放行整个库，正是"按事件过滤静默失效"的样子）；`event_id is None`
    （文档不在当前事件树里）= 不命中——树没建时视图为空，此时任何事件过滤都不该"放行全部"。
    """
    if event_ids is None:
        return evaluate

    def gated(doc: Doc | None, event_id: EventId) -> bool:
        # 事件那道门先判：不命中就不必再算谓词（两者是合取，顺序不影响结果，
        # 这里只是让"事件筛掉的那部分"连文档字段/谓词都不用求值）
        return event_id is not None and event_id in event_ids and evaluate(doc, event_id)

    return gated


def mask_from_callable(predicate, *, n_docs: int, event_of: Callable[[int], EventId],
                       read_doc: Callable[[int], Doc], needs_doc: bool,
                       live: np.ndarray | None = None) -> np.ndarray:
    """把**任意** `(doc, event_id) -> bool` 判定函数编译成全库布尔掩码。

    `doc_mask` 与谓词语言（`sentidb.predicate`）共用这一处循环：
    "哪条文档算命中"只写一遍，是"两种过滤模式结果一致"与"读写谓词一致"的**唯一**保障。
    `needs_doc=False` 时连 `read_doc` 都不调用（谓词只涉及内存中的字段时省掉整库读盘）。
    """
    if not isinstance(n_docs, (int, np.integer)) or isinstance(n_docs, bool) or n_docs < 0:
        raise ValueError(f"n_docs 必须为 ≥0 的整数，收到 {n_docs!r}")
    n = int(n_docs)
    live_array = _live_array(live, n)
    if needs_doc:
        mask = np.fromiter((predicate(read_doc(i), event_of(i)) for i in range(n)),
                           dtype=bool, count=n)
    else:
        mask = np.fromiter((predicate(None, event_of(i)) for i in range(n)),
                           dtype=bool, count=n)
    return mask if live_array is None else mask & live_array


def doc_mask(filters: QueryFilters, *, n_docs: int, event_ids: frozenset[int] | None,
             event_of: Callable[[int], EventId], read_doc: Callable[[int], Doc],
             live: np.ndarray | None = None) -> np.ndarray:
    """在**全库 doc_id 空间**上把文档级谓词编译成布尔掩码（预过滤的输入）。

    掩码长度恒为 `n_docs`，预过滤的打分对象就是 `np.flatnonzero(mask)`：空掩码意味着
    "连向量段都不用读"——谓词选择性高时的收益正来自这里。

    逐条判定的顺序与 doc_id 一致（`read_doc(i)` 按下标取文档），所以掩码、候选顺序与
    "按 doc_id 升序"这个贯穿全库的约定是同一条线。

    `live` 是**存活掩码**（长度同为 `n_docs`，True = 存活；None = 不做墓碑过滤）。
    它必须在这里生效而不是留给调用方"取完 ids 再筛一遍"：掩码是"哪条文档算命中"的
    **唯一**定义处，墓碑漏在这一层，pre 就会把已删文档查回来（而 post 不会）。注意它
    也管着下面那条"没有任何文档级谓词就返回全真掩码"的快路——默认查询（不带过滤条件）
    走的正是快路，忘了减墓碑，最常见的那个查询就会漏出已删文档。
    """
    if not isinstance(n_docs, (int, np.integer)) or isinstance(n_docs, bool) or n_docs < 0:
        # 与 mask_from_callable 里那一处刻意重复：下面这条"没有文档级谓词"的快路
        # **在调用 mask_from_callable 之前**就返回了，校验只留在那边，快路上的坏 n_docs
        # （负数/小数/bool）就会落到 np.ones 或长度比对上去报一句与 n_docs 无关的错——
        # 错误信息必须指向真正的原因，这是本模块贯穿始终的取舍。
        raise ValueError(f"n_docs 必须为 ≥0 的整数，收到 {n_docs!r}")
    if filters.sources is None and filters.time_range is None and event_ids is None:
        # 没有任何文档级谓词：掩码 = 存活掩码（没有墓碑时就是全真）。连 event_of 都不必调
        #
        # 这里的判据是**已解析**的 `event_ids` 而不是 `filters.event_ids`：调用方可能把
        # 一个别名集合解析成空集（事件全被合并走了），那不是"不过滤"而是"谁也不许过"。
        # 看原始字段就会在这条路上放行整个库——正是"按事件过滤静默失效"的样子。
        n = int(n_docs)
        live_array = _live_array(live, n)
        return np.ones(n, dtype=bool) if live_array is None else live_array.copy()

    predicate = compile_doc_predicate(filters, event_ids=event_ids)
    return mask_from_callable(predicate, n_docs=n_docs, event_of=event_of,
                              read_doc=read_doc,
                              needs_doc=needs_document_fields(filters), live=live)


def predicate_mask(predicate, *, n_docs: int, event_of: Callable[[int], EventId],
                   read_doc: Callable[[int], Doc],
                   live: np.ndarray | None = None,
                   event_ids: frozenset[int] | None = None) -> np.ndarray:
    """把谓词语言的节点编译成全库掩码。写操作（delete/update ... WHERE）与查询共用它。

    `event_ids` 是**已经过 `canonical_event` 解析**的存续事件 id 集合（解析别名要引擎，
    本模块刻意不认识它），语义与 `doc_mask` 的同名参数**逐条一致**：`None` = 不按事件
    过滤、空集合 = 全不过、文档不在当前树里 = 不命中（见 `_and_event_membership`）。

    它存在的原因是"谓词 × 事件"必须能**合取**：README 与设计文档给的典型问法是"微博上、
    这三天内、属于**这个事件**的、和这句话最像的 10 条"，而事件归属进不了谓词语言。
    不传它时（写路径与"只按谓词查"的调用方都这样）行为逐位不变。
    """
    return mask_from_callable(_and_event_membership(predicate.evaluate, event_ids),
                              n_docs=n_docs, event_of=event_of, read_doc=read_doc,
                              needs_doc=predicate.needs_document_fields(), live=live)


def passing_predicate_candidates(hits: list[tuple[int, float]], *, predicate,
                                 min_score: float | None,
                                 event_of: Callable[[int], EventId],
                                 read_doc: Callable[[int], Doc],
                                 live: np.ndarray | None = None,
                                 event_ids: frozenset[int] | None = None,
                                 ) -> list[tuple[int, float]]:
    """后过滤路径上的谓词版本，与 `predicate_mask` 共用同一个判定函数。

    `event_ids` 与 `predicate_mask` 的同名参数是同一个集合、同一套语义（后过滤不能再写
    一套事件判定，否则同一个 `--where --event-id` 换个 filter_mode 结论就不同）。
    """
    return pass_candidates_from_callable(
        hits, predicate=_and_event_membership(predicate.evaluate, event_ids),
        needs_doc=predicate.needs_document_fields(), min_score=min_score,
        event_of=event_of, read_doc=read_doc, live=live)


# ---- 打分（预过滤的内核）----


def normalize_rows(vectors: np.ndarray) -> np.ndarray:
    """按行 L2 归一化成 float32 常驻数组：与 `BruteForceIndex.build` **逐字一致**。

    余弦检索的两条实现（索引打分 / 预过滤打分）必须用同一套规则，否则同一个查询在
    两条路上会差最后几位，近似并列的名次就可能翻转，"两种模式结果一致"也就变成了
    "大多数时候一致"。形状/NaN/零向量的校验同样照抄索引的取舍：这三类错误都能静默地
    给出"看起来正常"的名次，所以宁可当场报错。
    """
    v = np.asarray(vectors, dtype=np.float64)
    if v.ndim != 2:
        raise ValueError(f"需要二维矩阵 (n, dim)，收到形状 {v.shape}")
    if v.size and not np.isfinite(v).all():
        raise ValueError("向量包含 NaN/Inf，拒绝打分（会污染全部检索结果）")
    if v.shape[0]:
        norms = np.sqrt((v * v).sum(axis=1))
        if not np.all(norms > 0.0):
            raise ValueError(
                f"第 {int(np.argmin(norms))} 行是零向量，无法归一化（余弦无定义）")
        v = v / norms[:, None]
    return v.astype(np.float32)


def normalize_query(query) -> np.ndarray:
    """查询向量归一化成 float64：与 `BruteForceIndex.search` 同一套规则（点积即余弦）。

    分数与查询模长无关，是"同一句话查两次结果相同"的前提之一。
    """
    q = np.asarray(query, dtype=np.float64).ravel()
    if not np.isfinite(q).all():
        raise ValueError("查询向量包含 NaN/Inf，无法计算相似度")
    norm = float(np.sqrt(q @ q))
    if norm == 0.0:
        raise ValueError("查询向量是零向量，余弦相似度无定义")
    return q / norm


def _score_inputs(vectors, labels, query) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """两个打分入口的公共前置：校验矩阵/标签、归一化查询（空候选留给调用方返回）。

    抽出来是因为 `score_labeled` 与 `score_normalized` 的差别**只该有一个**：要不要先
    归一化矩阵。校验与它的报错文案若各写一份，两条路的拒绝边界迟早在某个坏输入上分叉，
    而"同一条数据两条路给出不同结论"正是本项目最贵的那类错。

    检查顺序是契约的一部分（形状 → 标签数 → 查询向量的 NaN/零 → 维度）：每个坏参数都
    必须报在**最先说清原因**的那一条上。
    """
    matrix = np.asarray(vectors)
    ids = np.asarray(labels, dtype=np.int64).ravel()
    if matrix.ndim != 2:
        raise ValueError(f"vectors 必须是二维矩阵，收到形状 {matrix.shape}")
    if matrix.shape[0] != ids.size:
        raise ValueError(
            f"标签数与向量行数不一致：{ids.size} 个标签，{matrix.shape[0]} 行向量"
            f"（错位会让返回的 doc_id 整体偏，而每一行看起来都正常）")
    # 维度与"查了几个点"无关：空候选也要把坏参数拦下，否则"库里没数据"会替一个
    # 512 维的查询向量背锅，真正的原因（维度错配）要等到有数据才暴露
    q = normalize_query(query)
    dim = int(matrix.shape[1])
    if dim != q.size:
        raise ValueError(f"维度不符：向量 {dim} 维，查询 {q.size} 维")
    return matrix, ids, q


def score_labeled(vectors: np.ndarray, labels: np.ndarray, query,
                  *, k: int, min_score: float | None = None,
                  ) -> tuple[list[tuple[int, float]], int]:
    """给 `vectors[i]` 打分，标签是 `labels[i]`——**标签不再被当成行下标**。

    与 `score_subset` 的差别只有这一处，但它非有不可：分段之后，一个段的存活向量
    在内存里是一个**重新拼出来的矩阵**（`vectors_of(段)[掩码]`），而它的 doc_id
    是稀疏的（compaction 会挖洞）。`score_subset` 会把标签当行下标用
    （`full[ids]`），在那种矩阵上要么越界、要么**取到别人的行**。

    返回 `(命中的前 k 条, 通过 min_score 的条数)`。排序契约与两个索引、
    `merge_candidates` **逐字相同**：分数降序、并列按 doc_id 升序。

    **归一化只作用在这一条路上**（`normalize_rows` 是 float32 的、而分段索引连
    "归一化后的矩阵"一起常驻，见 `LocalIndex`）：于是"矩阵已经归一化"这个前提
    由 `score_normalized` 明说，而不是让这里对矩阵做**第二次**归一化——
    **它不幂等**（真库实测 1460 行里有 15 行会变 1 ulp），那会让分段索引与
    "现读段文件打分"两条路的分数不再逐位相同。
    """
    k = _positive_int(k, "k")
    matrix, ids, q = _score_inputs(vectors, labels, query)
    if ids.size == 0:
        return [], 0

    # 只归一化被选中的行：这正是"预过滤"的收益所在
    return _score_tail(normalize_rows(matrix), ids, q, k=k, min_score=min_score)


def score_normalized(vectors: np.ndarray, labels: np.ndarray, query,
                     *, k: int, min_score: float | None = None,
                     ) -> tuple[list[tuple[int, float]], int]:
    """`score_labeled` 的**已归一化**入口：矩阵与查询都已经按行 L2 归一化过。

    ## 为什么要多这一条路（G57）

    `score_labeled` 每次调用都要把矩阵 `normalize_rows(...)` 成 float32
    （真库 1460 × 512 实测 ~4.8 ms/次）。改造前那笔钱只在**建索引时**付一次
    （`BruteForceIndex.build` 就存的是归一化矩阵），而分段之后默认的
    `post + brute` 路径每查询一次就重付一次——G57 量到的"慢 4 倍"就是这个。
    Task 11 的修法是"把归一化后的矩阵连索引一起常驻"，于是打分这一端需要一条
    **不重复归一化**的入口。

    ## 与 `score_labeled` 的关系：尾部**逐字共享**（不是抄一份）

    本项目最贵的错是"两处各写一份打分规则、迟早在某一条路上分叉"（`_top_k` 的
    docstring 就为这件事而写）。所以这里**不**复制任何逻辑：校验与归一化查询落在
    `_score_inputs`，空候选、`_top_k`、`min_score` 的气泡落在 `_score_tail`，
    `score_labeled` 与 `score_normalized` 只是"要不要先归一化矩阵"这一个差别。

    **分数逐位相同**是设计的一部分、不是巧合：本函数拿到的矩阵正是
    `normalize_rows(...)` 的返回值（`LocalIndex` 缓存的），于是在同一个查询上
    `score_normalized(normalize_rows(M), ...)` 与 `score_labeled(M, ...)`
    走的是同一批 float32 输入、同一个 `@`、同一个 `lexsort`。

    ## 不做第二次归一化的理由（实测）

    `normalize_rows` **不幂等**：真库 `data/p4_verify/db` 的 6 个段上，
    对已经归一化的矩阵再跑一遍，1460 行里有 **3 行**、这 3 行里共 **15 个元素**
    会变 1 ulp（~1e-9 ~ 4e-9）——**行数 3 是行，15 是元素**
    （`seg-0004` 8 个元素、`seg-0005` 6 个、`seg-0006` 1 个）。
    出处是当时那支 ULP 幂等性探针的逐格读数（旧线脚本，已随 C 批删除）；早先这里把
    "15 个元素"写成了"15 行"，错在把元素数当成了行数。
    所以"缓存归一化矩阵 + 照旧调 `score_labeled`"是**错的**：它会让
    "分段索引的分数"与"现读段文件打分的分数"不再逐位相同，
    而 `tests/test_segmented_query.py` 逐条比 score 的用例钉的正是这件事。

    调用方契约：`vectors` 必须是归一化后的行（本函数**不**替你查这件事——
    再查一遍就是又付了一次那笔钱，而"忘了归一化"的表现是分数整体缩小，
    不是名次错乱，比"静默漏结果"轻得多，也由 `LocalIndex` 的构建处唯一保证）。
    """
    k = _positive_int(k, "k")
    matrix, ids, q = _score_inputs(vectors, labels, query)
    if ids.size == 0:
        return [], 0
    return _score_tail(matrix, ids, q, k=k, min_score=min_score)


def _score_tail(matrix: np.ndarray, ids: np.ndarray, q: np.ndarray,
                *, k: int, min_score: float | None,
                ) -> tuple[list[tuple[int, float]], int]:
    """打分内核的**尾部**（`score_labeled` / `score_normalized` 唯一共用的一段）。

    入参契约：`matrix` 已经是**归一化后的行**（float32 或更宽）、`ids` 已校验过长度、
    `q` 已归一化、`k` 已校验、`ids.size > 0`。前四件事由两个入口与 `_score_inputs`
    做完，尾部只负责"乘出来、按下界筛、排前 k"——**这三件事全项目只有这一份**。
    """
    scores = matrix @ q                         # float32 矩阵 @ float64 查询 → float64 分数
    if min_score is not None:
        keep = scores >= float(min_score)       # 下界含等号
        passing = int(keep.sum())
        ids, scores = ids[keep], scores[keep]
    else:
        passing = int(ids.size)
    if ids.size == 0:
        return [], 0
    return _top_k(ids, scores, k), passing


def _top_k(ids: np.ndarray, scores: np.ndarray, k: int) -> list[tuple[int, float]]:
    """top-k 的**唯一**排序实现：分数降序、并列按 doc_id 升序（`lexsort` 的主次键）。

    抽出来是让"局部 top-k"（段内检索 / `score_labeled`）与"全局归并"
    （`merge_candidates`）用同一段代码。各写一份的话，并列名次迟早在某一条路上分叉，
    而"同一份数据两次检索名次不同"是最难查的一类问题。
    """
    if ids.size == 0:
        return []
    order = np.lexsort((ids, -scores))[: min(k, ids.size)]
    return [(int(ids[row]), float(scores[row])) for row in order]


def score_subset(vectors: np.ndarray, doc_ids: np.ndarray, query,
                 *, k: int, min_score: float | None = None,
                 ) -> tuple[list[tuple[int, float]], int]:
    """只给 `doc_ids` 这些行打分并取 top-k（预过滤的打分内核）。

    它是 `score_labeled` 的**薄包装**：先把标签当行下标取出那些行（`full[ids]`），
    再把 `ids` 原样当标签交出去。归一化只作用在**被选中的行**上、返回
    `(命中的前 k 条, 通过 min_score 的条数)`、排序契约（分数降序、并列按 doc_id
    升序）这三件事的说明都在 `score_labeled` 那边，**不在这里重写一遍**——
    两处各写一份的话，"预过滤的打分规则"就长出第二个定义，迟早分叉。
    """
    ids = np.asarray(doc_ids, dtype=np.int64).ravel()
    full = np.asarray(vectors)
    return score_labeled(full[ids], ids, query, k=k, min_score=min_score)


def merge_candidates(groups: list[list[tuple[int, float]]], k: int,
                     ) -> list[tuple[int, float]]:
    """把每段交回的候选归并成**全局** top-k（多段归并，spec §4.1(3)）。

    ## 契约

    每个 `groups[i]` 是第 i 段交回的候选，**全部存活**，长度应当 ≥ `min(k, 本段存活行数)`
    ——存活行数 ≥ k 时这就是"不少于 k 条"，而短段/末段（存活行数 < k）要求的是**把活行全交出来**；
    只写"应当 ≥ k"是错的（计划原文如此，见下面"前提归谁保证"与计划文档的 G42）。
    含墓碑行或交不够都会让下面的证明失效，那两类失败有专门的用例钉着
    （`tests/test_merge.py` 的失败模式①②）。

    ## 正确性（三行反证法）

    设全局 top-k 中某点 p 落在段 S。若 p 在 S 内的存活本地排名 > k，则 S 内至少有 k 个
    存活点排在 p 前；这些点也参与全局竞争，故全局至少有 k 个点优于 p，与 p 属于全局
    top-k 矛盾。**因此只要每段返回不少于 k 个存活本地候选，多路归并绝不会漏掉全局 top-k。**

    ## 实现上的两个刻意选择

    * **不信任上游的顺序**：先把所有候选拼起来再整体排序一遍，而不是做一个"每段取队首"
      的 k 路归并。理由是后者要求"每个 group 已经按契约排好序"，而那是一个**没人强制**
      的前提——上游哪天返回了升序，k 路归并会静默给出错答案，整体重排不会。代价是
      `O(Σk · log Σk)`，在 `n_seg × k`（演示规模下几百个元素）这个量级上可以忽略。
    * **复用 `_top_k`**：全局排序与段内排序必须是同一段代码，否则并列名次会在两条路上
      分叉（见 `_top_k` 的说明）。

    ## 前提归谁保证（这一条必须写清楚，因为实现层面查不了）

    归并只看得到**交上来的候选**，看不到每段有多少存活行：`len(group)` 比 k 小，可能是
    "这一段一共就这么多活行"（合法，末段/短段就是这样），也可能是"这一段少交了"
    （违反前提）。二者在这里**无法分辨**，所以 `merge_candidates` 不替段内检索做判断、
    也不假装能守住那条前提——它由 Task 8 的 `LocalIndex.search` 返回契约保证
    （不足 k 就翻倍 `nprobe` 补拉，直到 `nprobe == nlist`）。
    违反前提的后果有专门的用例钉着（`tests/test_merge.py`）：**静默丢掉一条全局 top-k**。
    """
    k = _positive_int(k, "k")          # 先校验：空候选也**必须**把坏 k 拦下
    collected_ids: list[int] = []
    collected_scores: list[float] = []
    for group in groups:
        for doc_id, score in group:
            collected_ids.append(int(doc_id))
            collected_scores.append(float(score))
    if not collected_ids:
        return []
    return _top_k(np.asarray(collected_ids, dtype=np.int64),
                  np.asarray(collected_scores, dtype=np.float64), k)


def pass_candidates_from_callable(hits: list[tuple[int, float]], *, predicate,
                                  needs_doc: bool, min_score: float | None,
                                  read_doc: Callable[[int], Doc],
                                  event_of: Callable[[int], EventId],
                                  live: np.ndarray | None = None,
                                  ) -> list[tuple[int, float]]:
    """在候选（已按分数降序）上应用**任意**判定函数与 `min_score`，返回全部通过的候选。

    与 `mask_from_callable` 配对：预过滤走掩码、后过滤走候选，但"什么算命中"由同一个
    判定函数说了算。刻意不截断到 k——调用方要用"通过了多少条"决定要不要扩大候选重试，
    也要用它算 `filtered_out`。
    """
    live_array = _live_array(live, None)
    passed: list[tuple[int, float]] = []
    for doc_id, score in hits:
        if live_array is not None and not _is_live(live_array, doc_id):
            continue
        if min_score is not None and score < float(min_score):
            continue
        if not predicate(read_doc(doc_id) if needs_doc else None, event_of(doc_id)):
            continue
        passed.append((doc_id, score))
    return passed


def passing_candidates(hits: list[tuple[int, float]], *,
                       filters: QueryFilters, event_ids: frozenset[int] | None,
                       event_of: Callable[[int], EventId],
                       read_doc: Callable[[int], Doc],
                       live: np.ndarray | None = None) -> list[tuple[int, float]]:
    """在候选（已按分数降序）上应用文档谓词与 `min_score`，返回**全部**通过的候选。

    刻意不在这里截断到 k：调用方要用"通过了多少条"判断"够不够 k、要不要扩大
    oversample 重试"，也要用它算 `filtered_out`——截断过的列表这两个数都说不清。

    文档只在这条候选**真的需要**时才去读（`needs_document_fields`）：谓词只涉及事件或
    分数时，读盘纯属浪费，而后过滤会跨轮反复碰到同一批候选。

    `live` 与 `doc_mask` 里的是同一个存活掩码（语义、长度要求一致）。索引本来就是
    "存活向量的快照"，正常情况下这里一条墓碑都碰不到；仍然过一遍是因为**"不返回已删
    文档"这条不变量该由判定处保证，而不是由"索引建得对"间接保证**——索引哪天换成按
    物理行建（比如加了新后端），墓碑就会从这里漏出去，而那时没有任何东西会报错。
    """
    predicate = compile_doc_predicate(filters, event_ids=event_ids)
    return pass_candidates_from_callable(
        hits, predicate=predicate, needs_doc=needs_document_fields(filters),
        min_score=filters.min_score, event_of=event_of, read_doc=read_doc, live=live)


def candidate_schedule(k: int, oversample: int) -> list[int]:
    """后过滤的候选量序列：`k*oversample` 起步、每轮翻倍，共 `_POST_ROUNDS` 轮。

    把"重试策略"放在查询层（而不是散在调用方的循环里）：轮数是**语义的一部分**——
    少一轮就可能少返回一条本该能被找到的文档，多一轮只是白读一遍候选。
    返回列表而不是无限生成器，是为了让调用方不必自己数轮次（数错一次就是这类 bug）。
    """
    first = _positive_int(k, "k") * _positive_int(oversample, "oversample")
    return [first * 2 ** round_index for round_index in range(_POST_ROUNDS)]


# ---- 参数规整 ----
#
# 这几个小函数存在的唯一理由是**错误信息**：查询条件来自 CLI/Web 的字符串拼接，
# "sources='weibo' 被当成 7 个平台"这类错误必须当场说清楚，而不是查出一堆空结果。


def _string_tuple(value, name: str) -> tuple[str, ...]:
    if isinstance(value, str):
        raise ValueError(
            f"{name} 需要一组字符串，收到单个字符串 {value!r}"
            f"（只给一个平台也要写成 ({value!r},)）")
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError(f"{name} 需要可迭代的一组字符串，收到 {value!r}") from exc
    for item in items:
        if not isinstance(item, str):
            raise ValueError(f"{name} 里只能放字符串，收到 {item!r}")
    return items


def _int_tuple(value, name: str) -> tuple[int, ...]:
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        raise ValueError(
            f"{name} 需要一组整数，收到单个整数 {value!r}（只给一个事件也要写成 ({value!r},)）")
    try:
        items = tuple(value)
    except TypeError as exc:
        raise ValueError(f"{name} 需要可迭代的一组整数，收到 {value!r}") from exc
    out = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, (int, np.integer)):
            raise ValueError(f"{name} 里只能放整数事件 id，收到 {item!r}")
        out.append(int(item))
    return tuple(out)


def _time_range(value) -> tuple[float, float]:
    """时间窗规整成 `(lo, hi)` 两个有限或无穷的浮点数；NaN 与倒置的窗口一律拒绝。"""
    try:
        lo, hi = value
    except (TypeError, ValueError) as exc:
        raise ValueError(f"time_range 需要 (lo, hi) 两个数，收到 {value!r}") from exc
    lo = _number_or_inf(lo, "time_range[0]")
    hi = _number_or_inf(hi, "time_range[1]")
    if math.isnan(lo) or math.isnan(hi):
        # NaN 与任何数比较都是 False：窗口会**默默**吞掉全部文档，这种错误最难查
        raise ValueError(f"time_range 不能含 NaN，收到 {value!r}")
    if lo > hi:
        raise ValueError(f"time_range 的下界不能大于上界：收到 [{lo}, {hi})")
    return (lo, hi)


def _score(value, name: str) -> float:
    number = _number_or_inf(value, name)
    if math.isnan(number):
        # NaN 下界：任何分数都不 ≥ NaN → 结果永远为空，同样是"静默失效"
        raise ValueError(f"{name} 不能是 NaN，收到 {value!r}")
    return number


def _positive_int(value, name: str) -> int:
    """把"必须是 ≥1 的整数"写成一句明确的话（bool 是 int 的子类，必须单独拦下）。"""
    if not isinstance(value, (int, np.integer)) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} 必须为 ≥1 的整数，收到 {value!r}")
    return int(value)


def _live_array(live, n_docs: int | None) -> np.ndarray | None:
    """规整存活掩码：必须是**一维布尔数组**，给 `n_docs` 时长度还必须与之一致。

    为什么卡得这么死：掩码按 doc_id 索引，短一位就不是"少过滤几条"而是**整体错位**
    （第 i 位说的是第 i-1 条文档），而错位的掩码不会报错，只会安静地给出另一批结果。
    非布尔的数组（如 `[0, 1, 1]`）同样危险：`&` 之后掩码变成整数数组，`flatnonzero`
    照样能跑——必须在这里拦下。
    """
    if live is None:
        return None
    array = np.asarray(live)
    if array.ndim != 1 or array.dtype != bool:
        raise ValueError(
            f"live 必须是一维布尔数组（True=存活），收到形状 {array.shape}、"
            f"dtype={array.dtype}"
        )
    if n_docs is not None and array.shape[0] != n_docs:
        raise ValueError(
            f"live 长度必须等于 n_docs（{n_docs}），收到 {array.shape[0]}"
            f"（掩码按 doc_id 索引，长度不符就是整体错位）"
        )
    return array


def _is_live(live: np.ndarray, doc_id: int) -> bool:
    """候选是否存活；掩码盖不住这个 doc_id 时**报错**而不是当成"没删"。

    静默放行会让已删文档回到结果里（最坏的那种错），静默丢弃又会让活的文档消失
    （同样查不出来）——所以只有一声明确的报错是对的。
    """
    if not 0 <= doc_id < live.size:
        raise ValueError(
            f"存活掩码盖不住候选 doc_id={doc_id}（掩码长度 {live.size}）："
            f"live 必须按 doc_id 索引并覆盖整个 doc_id 空间（长度 = n_docs）"
        )
    return bool(live[doc_id])


def _number_or_inf(value, name: str) -> float:
    """数字校验（bool 不是数：它会悄悄变成 0.0/1.0，是"看起来对"的坏输入）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ValueError(f"{name} 必须是数，收到 {value!r}")
    return float(value)
