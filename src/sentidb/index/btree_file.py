"""持久化 B+ 树。

算法沿用线 4 的内存版（插入 / 分裂 / 借位 / 合并 / 范围扫描都已写好并被 fuzz 过），**本模块只
加一件事：结点住在页里**。所以这里只写"落盘"这一层为什么这么写——以及**落盘才会出现、内存版里
根本不会发生的错法**（分裂后忘写父结点：本进程内查询全对，重开就断）。

## 页面格式（v2 —— 魔数 `SDBTREE2`）

    文件头（32 字节）
      [0:8]   MAGIC  b"SDBTREE2"
      [8:12]  order            u32
      [12:20] root_page_id     u64（0 = 空树）
      [20:28] npages           u64
      [28:32] 保留（恒 0）

    页面（PAGE_SIZE = 4096 字节）
      [0]      kind       0=leaf 1=internal
      [1:5]    n          u32    这个结点的键数
      [5:13]   next_page  u64    叶子链（内部结点恒 0）
      [13:17]  n_vals     u32    叶子的值总数（内部结点恒 0）
      [17:...] keys       n     × 键条目（两种形态，见下）
               counts     n     × [u16]        叶子：每个键挂几个值
               values     n_vals × [u64]       叶子
               children   n+1    × [u64]       内部

    键条目（**叶子压、内部结点不压**）
      叶子的第 1 个键，以及**内部结点**的每一个键：
        [u16 0x8000|整键字节数][整键字节]
      叶子第 2 个键起（页内前缀压缩，**前缀基 = 同一页的上一个键**）：
        [u16 后缀字节数][u8 共享前缀字节数][后缀字节]
      ⇒ 单个键条目**永远不会比** `2 + 整键字节数` 更大：共享前缀 ≥ 1 时省下的前缀字节数 ≥
        新加的那 1 个 u8（前缀为 0 时不加这个字节）。

    整键字节（`EntityKey.as_tuple()` 那种字符串元组的编码）
      [u16 段数]
      每段： [u16 0xFFFF]                    ← 与**上一段完全相同**（这是唯一的去重）
             或 [u16 字节数][UTF-8 字节]
      ⇒ 真库 `user.src_id` 的键从 78 B（v1 的 JSON 文本）降到 **44 B**。

⇒ **一页装多少条，由"这一页的字节数 ≤ 4096"决定**（T-l2）：`order` 只是条数上限，不再是装满目标。

## 为什么 v2 改这三处（每一条都对应一个会静默出错的形状）

1. **键编码去重（78 → 44 B）**：索引键是 `(kind, 值的保序形式, src_id)`，而 `src_id` 列的值**就是**
   `src_id` ⇒ 同一个 32 B 在键里写了两遍。只去**相邻**重复是有意的——不相邻的重复不省字节，而
   "全局去重"会把一个普通元组改成需要另一张表的形状。
2. **前缀压缩只压叶子，内部结点的分隔键一个字节都不压**：内部结点存的是**分隔键**（分裂时复制
   上去的右叶子首键），它是 `bisect_right` 决定"往哪个孩子走"的边界判据。真正的失效形态是 ①
   **格式混写**（写侧压了、读侧按整键解，解出来的分隔键是错的）；② 边界判据多依赖一处"同页前
   一条"的共享状态，错一处分隔键就错一片。所以护栏是**格式选择 + 读侧硬报错**：只压叶子（前缀
   基固定在同一页），内部页的键按整键存，读侧见到内部页里的压缩条目**当场报 `Corrupt`**。
3. **`MAGIC` 升 `SDBTREE2`**：拿 v2 的读法去解 v1 的页**不会越界报错**，只会解出一堆垃圾键；垃圾
   索引的症状是"查不到"（不是报错）。所以旧魔数必须 `UnsupportedFormat`（消息里给
   `rebuild_indexes()` 这条下一步），而且**失败路径一个字节都不写**。v1 没有只读兼容分支。

**缩键与"B/条"的关系（别写反）**：`order = 32` 时一页最多 32 条 ⇒ `4096 / 32 = 128 B/条` 是
**地板**，与键多长无关。所以缩键**不改文件字节数**（页数由 order 与分裂点决定），它改的是**每条
载荷**（`78+8+4` → `44+8+4`）。`order = 32` 时实测真实库 190.6 B/条；装满判据换成字节之后：

* **触发**：`_page_blob(page)` 的长度 > `PAGE_SIZE`，或者键数 > `order`（后者是兜底，防"键短到
  一页能装下比 order 更多条"时页里条数无界）；**分裂点** `_split_point()`：字节满且有新键落在
  **最右端** ⇒ **右倾**（左页吃到 95% 的字节预算就被封存）；否则按**字节均衡**（并列取小 k）。
* **为什么右倾**：按 key 升序装载时新键永远在最右端，均衡分裂会把左页永久钉在 50%（真实库里有
  6 棵树正是 0.50–0.53）。右倾让顺序装载的填充率到 **0.943**。
* **代价**（实测，19 棵 580,385 条）：叶子分裂 27,291 → 5,981，总分裂 28,567 → 6,061；装载耗时
  119.6 s → 175.2 s（**1.47×**，编码一遍的优化已计入）。
* **随机插入**（增量 `put_row` 的形状）仍只有 **0.686** 填充率：5/5 均衡分裂的均衡值就是 ~0.69，
  这是数学上限。⇒ `≤60 B/条` 只在**重建路径**（有序装载）达成，增量路径是 64.5 B/条。

**`order` 与键长已经解耦**：`MAX_INDEX_KEY`（115 B）是**业务契约**，不随 order 变；一条 ≤115 B 的
键永远装得进一页（`17 + 2 + 115 + 2 + 8 = 144`）。`multimodel.max_key_bytes(order)` 现在只用来
**说明这段历史**（order=255 时它给 13 B，若拿它卡键长，真实库 83.2% 的条目会被当场拒掉）。

## 坏数据：人话 + 不挂死

坏页/坏指针**不是**"内部异常漏出去"，也不是"转圈转到被强杀"：**页内读取越界**（逐键计数、值、孩
子页号按页头计数读出了页尾）⇒ 读之前先用 `_need()` 算一次总长度，越界报 `Corrupt`——**不漏
`struct.error`**；**页号越界**（`0`、`> npages`、指向文件外）⇒ `_read_page` 入口就报 `Corrupt`——
**不漏负偏移的 `OSError`**；**页指针成环**（孩子的页号指回自己或祖先、`next_page` 指回自己）⇒
下行（`_descend` / `_leaf_for` / `_leftmost_leaf`）、叶子链（`_leaf_chain`）与 `stats` 的遍历都带
`visited` 集合，重复访问报 `Corrupt`——**不挂死**（`Corrupt` 继承 `ValueError`）。

**计划原文的页面格式有两处写不成**（见 `docs/superpowers/plans/2026-09-29-sentidb-multimodel-line5.md`
的 G105 条）：1. 它写的是"keys n × [u16 长度][utf-8 字节]"，编码时对非字符串键做了 `str(k)`——而
**这里的键是字符串元组**，`str(("a","1"))` 落盘读回来是个**字符串**，于是重开之后 `get(("a","1"))`
拿元组去 `bisect` 一串字符串，当场 TypeError；现在键按"段数 + 每段 UTF-8"编码、解码回元组，**读
回来的键与写进去的键 `==` 且同序**。2. 它写的是"leaf n × [u64 value]"，即"值数 = 键数"，并声称
"一页里同一个 key 只会出现一次"——**这句话在重复值面前是假的**，而重复值是常态（`voteup_count = 0`
实测 368 条）；现在每页带一个逐键值数 `counts`，否则一个键的 20 个值会被读成 20 个"只有一个值的
键"。

## 四条决定

1. **页号从 1 开始，0 表示"没有"**：文件头里 `root_page_id = 0` 就能干净地表示空树。
2. **每次结点变更立刻写回该页**，不做延迟刷盘：这一层的**唯一**消费者是索引的提交路径，而它要的
   是"写完就能 fsync 后生效"；攒着写会把"哪些页还没落盘"变成一个必须跟踪的状态。
3. **页面溢出当场报错**，不自动加大 order：静默加大 order 会让"同一个库用不同 order 打开"变成合
   法，而 B+ 树的形状是依赖 order 的。（代价：**一个键的值多到一页装不下时本层装不了**。）
4. **"暂时超载"的页不写盘**：先改内存里的结点，超过 order 就分裂（两半各写一次）。

## 崩溃一致性

`fsync()` 之前不承诺任何东西；`npages` 每次分配都先写文件头，而文件头里的页数**必须与文件长度自
洽**（打开时校验）——所以"页分配了但没写完"这种半截文件在打开时就被挡住。更细的崩溃（例如叶子分
裂写了新页、还没写回父结点）会丢掉新页：**索引是可从事实来源重建的派生结构**（spec §6 的
I-MODEL），坏了就重建。

## 与内存版的关系

线 4 的内存版**已经删了**，`tests/test_btree_file.py` 里也**没有**对拍用例——这一层的判据是它自
己的落盘用例。本模块**不做**的：叶子链以外的读优化（页缓存只有一个"按页数封顶的 LRU"，没有预
读、没有淘汰回调）、空间回收。

⚠️ **"空间回收"这一条原来写着"交给 compaction，与行段的墓碑同理"——那是假的**：那句话描述的回收
文件已经删了，而 `idx-*.btree` **从来不在它们的输入里**。**后果**：`_merge` 会把被并掉的页**留在
文件里、不再可达**，而**没有任何代码回收它们** ⇒ **索引文件的空间只增不减**。**今天的影响是零**：
实测生产库全部 16 个 `idx-*.btree`、7,546 页**全部可达、孤儿页 0**（`leaf_keys_min = 16 =
order // 2`）⇒ 这是"未兑现的承诺"，不是"正在漏空间"——但只要真跑删除/更新循环，`_merge` 就会开
始留孤儿页。要真做的话路子是现成的：**重建一棵新树再 `os.replace`**。
"""
from __future__ import annotations

import bisect
import os
import struct

#: **一个类，不是两处定义**：`UnsupportedFormat` / `Corrupt` 住在 `storage/segment_kind.py`
#: （三方共用，D-10）。再定义同名类会让调用方抓不到。
from sentidb.storage.segment_kind import Corrupt, UnsupportedFormat

PAGE_SIZE = 4096
#: 当前格式。**v1 是 `b"SDBTREE1"`**：不升魔数就会把 v1 的文件读成垃圾键——而垃圾索引不报错。
MAGIC = b"SDBTREE2"
#: v1 的魔数：**只用来认出来并拒绝**，没有任何按它解析的分支。
_OLD_MAGIC = b"SDBTREE1"
#: magic, order, root_page_id, npages, 保留 —— 32 字节
_HEADER = struct.Struct("<8sIQQI")
#: kind, n, next_page, n_vals —— 17 字节
_PAGE_HEAD = struct.Struct("<BIQI")
LEAF, INTERNAL = 0, 1
_U16 = struct.Struct("<H")
_U64 = struct.Struct("<Q")
_MAX_VALUE = 1 << 64
#: 键条目第一 u16 的最高位 = "这是整键"（不是"后缀"）。剩下的 15 位是整键字节数。
_FULL_KEY = 0x8000
#: u16 除标志位以外能表示的整键字节数上限。
_MAX_KEY_BLOB = 0x7FFF
#: 段编码里的 `0xFFFF`：这一段与**上一段**完全相同。所以单个段最长 0xFFFE。
_SEGMENT_REPEAT = 0xFFFF
_MAX_SEGMENT = _SEGMENT_REPEAT - 1
#: 页内前缀压缩的共享前缀存在 u8 里（≥255 就只压 255，余下当后缀）。
_MAX_PREFIX = 0xFF
#: **右倾分裂**时左页的字节预算（占一页的 95%）。为什么不是 100%：右倾造出的左页**不会再收到
#: 新键**（新键都比它大），但**值**还会挂到已有键上；刚好装满的页收到一个新值就要再分裂一次
#: （写放大）。5% 的代价是每条多 2.6% 的页数。
_LEAN_FILL = 0.95
_LEAN_BUDGET = int(PAGE_SIZE * _LEAN_FILL)
#: 页缓存**每棵树**的默认上限（页数）。**为什么要上限**：读路径会把整棵树走一遍（`verify()` 就是
#: 逐棵全扫），而缓存原来是"无上限、也不淘汰"的 ⇒ 内存占用随数据量**线性涨**，没有任何一格会把它
#: 拉回来。实测 `_scratch/bge_full/mm` 跑完一次 `mm-verify`：全部实例合计留了 8,516 页、单棵树最多
#: 2,003 页，× 4096 B ≈ 33 MB 裸页（解析成 Python 对象之后更大）。⇒ **上限的作用是"封顶"，不是
#: "省当下的内存"**：33 MB 本来也解释不了 verify 峰值 RSS 1.10 → 1.45 GB（docs/17 §3.3），所以这个
#: 数不许被当成调参依据。
#:
#: **为什么默认是 4096 而不是更小**（试过 1024）：1024 页会让本仓库真实库里那几棵大索引
#: （`idx-user-src_id` 2,003 页等）在**一次全扫里就被淘汰**，代价是实测 verify **16.9 s → 19.5 s
#: （+15%）**，而省下的只有 8,516 → 6,422 页 ≈ **8.4 MB** ⇒ 净亏。4096 页 ≈ 16 MB/棵，
#: **比任何现有索引都大**（最大 2,003 页）⇒ 在 1× 规模上**不触发淘汰、零墙钟代价**；而 100× 规模
#: 时每棵树仍被钉在 16 MB 以内，不再是"涨到 GB 级"。**上限只影响内存，不影响任何一页的内容**
#: （见 `_remember`）。
DEFAULT_MAX_CACHED_PAGES = 4096


def _leaf_bytes(keys, values) -> int:
    """这一批 (键, 值) 作为**一页叶子**时，页格式会占多少字节（不含页尾补零）。

    与 `_write_page` **同一套算术、同一个编码器**（`_encode_keys`）：前缀压缩按"同页上一个键"算，所以"一页装不装得下"只能按"这一页的键序"去算。"""
    return (_PAGE_HEAD.size + len(_encode_keys(keys, compress=True))
            + _U16.size * len(keys)
            + _U64.size * sum(len(values_) for values_ in values))


def _internal_bytes(keys) -> int:
    """内部结点版的同一件事（分隔键按整键、不压；k 个键 ⇒ k+1 个孩子）。"""
    return (_PAGE_HEAD.size + len(_encode_keys(keys, compress=False))
            + _U64.size * (len(keys) + 1))


def _page_blob(page) -> bytes:
    """这一页按页格式的**完整字节**（含页头、不含页尾补零）。

    **"满了没有"与"写盘"共用同一份字节**：编码是全页 O(条数) 的活，每插入一条编码两遍会让重建
    慢一倍——实测按 key 有序装载 580,385 条时，改前 152.8 s、编码两遍 258.7 s、编码一遍 200.8 s。
    """
    body = bytearray()
    if isinstance(page, _LeafPage):
        # 叶子：页内前缀压缩
        body += _encode_keys(page.keys, compress=True)
        flat = [value for values in page.values for value in values]
        for values in page.values:
            body += _U16.pack(len(values))
        for value in flat:
            body += _U64.pack(value)
        head = _PAGE_HEAD.pack(LEAF, len(page.keys), page.next_page, len(flat))
    else:
        # 内部结点：**分隔键按整键写，不压**（理由见模块 docstring 第 2 条）
        body += _encode_keys(page.keys, compress=False)
        for child in page.children:
            body += _U64.pack(child)
        head = _PAGE_HEAD.pack(INTERNAL, len(page.keys), 0, 0)
    return head + bytes(body)


def _page_bytes(page) -> int:
    """这一页现在占多少字节——**"满了没有"的唯一判据**（见 `BTreeFile._put`）。"""
    return len(_page_blob(page))


def _need(pid: int, pos: int, need: int, *, what: str) -> None:
    """页内读取的边界门：`[pos, pos+need)` 必须落在这一页里。

    **先算总长度再读**，坏页在第一次 `struct.unpack_from` 之前就报人话——否则漏出去的是 `struct.error`。
    """
    if need < 0 or pos < 0 or pos + need > PAGE_SIZE:
        raise Corrupt(
            f"页 {pid} 的{what}读越界：要从偏移 {pos} 读 {need} 字节，而一页只有 "
            f"{PAGE_SIZE} 字节——页头里的计数与内容对不上（索引文件坏了，"
            f"可从行段 rebuild_indexes() 重建）")


class _Page:
    __slots__ = ("page_id", "keys")

    def __init__(self, page_id: int) -> None:
        self.page_id = page_id
        self.keys: list = []


class _LeafPage(_Page):
    __slots__ = ("values", "next_page")

    def __init__(self, page_id: int) -> None:
        super().__init__(page_id)
        self.values: list[list] = []      # 与 keys 一一对应，每个是一个 value 列表
        self.next_page = 0                # 叶子链：范围扫描靠它，不每次从根下来


class _InternalPage(_Page):
    __slots__ = ("children",)

    def __init__(self, page_id: int) -> None:
        super().__init__(page_id)
        self.children: list[int] = []     # 路标：k 个键 ⇒ k+1 个孩子


class BTreeFile:
    """页式 B+ 树。键是**短字符串元组**（`EntityKey.as_tuple()` 的产物），值是 u64。

    `order` = 每个结点**最多**多少个键（内部结点则最多 order+1 个孩子）。它现在是**上界，不是
    目标**：一页装多少条由**字节**说了算（`_page_bytes` > `PAGE_SIZE` 就分裂），`order` 只在
    "键短到一页能塞下比 order 更多条"时兜底——**宁可少装，不肯让 `n` 越过 order**（页头里
    `n > order` 在读侧就是"页坏了"）。
    结点落盘后键数下界是 `_min`（根除外），删除时的借位/合并就为守这条下界。`_min` **不跟
    order 走**：order 现在是个大上界（255），跟它走会让"按字节装满"的页永远被判成欠载。取
    `max(2, order // 16)`，并保证"两个欠载结点合并后仍装得下一页"：
    `2 × (_min − 1) × (2 + MAX_INDEX_KEY + 2 + 8) ≤ PAGE_SIZE` ⇒ `_min ≤ 17`（order=255 时
    `_min = 15`、order=32 时 `_min = 2`）。
    """

    def __init__(self, path, *, order: int = 64, create: bool = False,
                 max_cached_pages: int | None = DEFAULT_MAX_CACHED_PAGES) -> None:
        if isinstance(order, bool) or not isinstance(order, int):
            raise ValueError(f"order 必须是整数，收到 {type(order).__name__}：{order!r}")
        if order < 3:
            raise ValueError(f"order 至少为 3，收到 {order!r}（再小就不是树了）")
        if order > 0xFFFFFFFF:
            raise ValueError(f"order 超出 u32 能存的范围：{order!r}")
        # 页缓存上限：`None` = 不设上限（旧行为，留给"我要把整棵树钉在内存里"的调用方）。
        # **在开文件之前校验**：参数错要在文件句柄、文件字节都还没碰的时候抛。
        if max_cached_pages is not None:
            if isinstance(max_cached_pages, bool) or not isinstance(max_cached_pages, int):
                raise ValueError(
                    f"max_cached_pages 必须是整数或 None，收到 "
                    f"{type(max_cached_pages).__name__}：{max_cached_pages!r}")
            if max_cached_pages < 1:
                raise ValueError(
                    f"max_cached_pages 至少为 1 页，收到 {max_cached_pages!r}"
                    f"（要“不设上限”请显式传 None）")
        self.max_cached_pages = max_cached_pages
        self.order = order
        #: 欠载下界。**不取 order // 2**：`order` 已经是"条数上限"而不是"装满目标"，取一半会把
        #: 正常装满的页判成欠载，删除路径会天天合并（写放大）。硬要求见类 docstring。
        self._min = max(2, order // 16)
        self.path = str(path)
        if create:
            self._fh = open(self.path, "w+b")
            self.root_page_id = 0
            self._npages = 0
            self._write_header()
        else:
            # **文件不存在就不许"顺手建一个空的"**：拼错的索引路径静默给出空索引，症状是"索引
            # 里就是没有这条数据"，而真相是"你打开的不是那个文件"。
            if not os.path.exists(self.path):
                raise FileNotFoundError(
                    f"索引文件不存在：{self.path}——建库要显式给 create=True")
            self._fh = open(self.path, "r+b")
            try:
                self._read_header()
            except BaseException:
                # 拒绝打开时**不留半开的写句柄**（`UnsupportedFormat` 也一样）：
                # 关句柄不会写字节——失败路径一个字节都不许改。
                self._fh.close()
                raise
        #: 页缓存：`{页号: 页}`。**`dict` 的插入序就是 LRU 序**（命中要删了重插，见 `_touch`），
        #: 上限是 `max_cached_pages`，`None` = 不淘汰（旧行为）。**属性名与语义保持不变**：`len()`
        #: 可数、`in` 可判——`_scratch` 的探针就是靠 `len(btree._cache)` 数缓存页的。
        self._cache: dict[int, _Page] = {}

    # ------------------------------------------------------------ 文件头

    def _write_header(self) -> None:
        self._fh.seek(0)
        self._fh.write(_HEADER.pack(MAGIC, self.order, self.root_page_id,
                                    self._npages, 0))

    def _read_header(self) -> None:
        self._fh.seek(0)
        blob = self._fh.read(_HEADER.size)
        if len(blob) != _HEADER.size:
            raise ValueError(
                f"B+ 树文件头不完整：{self.path} 只有 {len(blob)} 字节，"
                f"文件头要 {_HEADER.size} 字节——这个文件不是一棵完整的树")
        magic, order, root, npages, _ = _HEADER.unpack(blob)
        # **魔数校验在任何解析之前**：旧格式的页按新格式解不会越界，只会解出垃圾键——而垃圾索引
        # 的症状是"查不到"，不是报错。
        if magic != MAGIC:
            if magic == _OLD_MAGIC:
                raise UnsupportedFormat(
                    f"这个索引是旧格式（魔数 {magic!r}，当前是 {MAGIC!r}）：{self.path}——"
                    f"页内的键编码已经改过，按新格式读会把键读成垃圾（不报错，只表现为"
                    f"查不到）。索引是可从行段重建的派生结构：若这个库已经是 "
                    f"`format_version: 2`，请用 MultiModelStore.rebuild_indexes() 重建全部索引。"
                    f"⚠️ 若这个库本身还是 `format_version: 1`，它会**先在版本门被整体拒开**、"
                    f"根本走不到索引这一层 ⇒ 那种库不能在这里重索引，必须**用迁移脚本从 "
                    f"raw 重建**（`scripts/migrate_line5_task14.py`）。"
                    f"本文件**一个字节都没有改动**")
            raise ValueError(f"这不是一个 B+ 树索引文件（魔数 {magic!r}）：{self.path}")
        if order != self.order:
            # **order 是结构的一部分**（`_read_page` 用 `n > order` 判坏页、分裂点也按它与字节
            # 一起定），所以不许"用另一个 order 打开同一棵树"。页格式一个字节都没变（拿
            # `BTreeFile(..., order=32)` 打开旧索引仍然完全正确），变的只是"哪一页装多少条"，
            # 所以不需要升魔数——`rebuild_indexes()` 会按当前 order 重建。失败路径一个字节都不写。
            raise UnsupportedFormat(
                f"这个索引是用 order={order} 建的，现在用 order={self.order} 打开："
                f"{self.path}——B+ 树的形状依赖 order（页里能装几条、页头 `n ≤ order` 的"
                f"校验都按它），换一个不能继续用。索引是可从行段重建的派生结构：若这个库"
                f"已经是 `format_version: 2`，请用 MultiModelStore.rebuild_indexes() 按当前 "
                f"order 重建全部索引。⚠️ 若这个库本身还是 `format_version: 1`，它会**先在"
                f"版本门被整体拒开**、根本走不到索引这一层 ⇒ 必须**用迁移脚本从 raw 重建**"
                f"（`scripts/migrate_line5_task14.py`）。"
                f"本文件**一个字节都没有改动**")
        self.root_page_id = root
        self._npages = npages
        # 页数必须与文件长度自洽——半截的页文件在这里就被挡住
        want = _HEADER.size + npages * PAGE_SIZE
        got = os.path.getsize(self.path)
        if got != want:
            raise ValueError(
                f"B+ 树文件的页数与文件头不符：头里说 {npages} 页（共 {want} 字节），"
                f"实际 {got} 字节——有一页没写完")

    # ------------------------------------------------------------ 页读写

    def _offset(self, pid: int) -> int:
        return _HEADER.size + (pid - 1) * PAGE_SIZE

    def _alloc(self) -> int:
        """分配一个页号。**先把页数写进文件头**——"分配了却没写页"会在下次打开时被长度校验抓住。"""
        self._npages += 1
        self._write_header()
        return self._npages

    # ------------------------------------------------------------ 页缓存

    def _remember(self, page) -> None:
        """把一页放进缓存（本来就在缓存里 ⇒ "移到最新"），超上限就淘汰最旧的那页。

        **为什么淘汰是安全的**：`_write_page()` 是**先写文件、后进缓存**，`_read_page()` 也只把盘上
        的字节解析成对象 ⇒ 缓存里从来没有"只存在于内存、还没落盘"的页，扔掉一份内存副本最多多读
        一次盘、绝不少写一次盘。**这条不变量必须一直成立**：若哪天有人在写完盘之前就把页放进缓存，
        淘汰会把那次写静默丢掉，而症状是"重开库少一条索引项"（比报错难查得多）。

        **为什么是普通 `dict`**：不引入新依赖、不用 `functools.lru_cache`（它管不了"页对象"这种带
        身份的东西），也不改 `_cache` 的形状；`next(iter(...))` 取到的就是最早插入的那页。
        """
        cache = self._cache
        cache.pop(page.page_id, None)      # 已在缓存里 ⇒ 先摘掉，再插到队尾 = "移到最新"
        cache[page.page_id] = page
        limit = self.max_cached_pages
        if limit is not None:
            # `while` 而不是 `if`：调用方可以在运行时把上限改小，这里保证"返回后 len ≤ limit"。
            while len(cache) > limit:
                cache.pop(next(iter(cache)))    # 最早插入的那页 = 最久没被碰过的那页

    def _touch(self, pid: int):
        """缓存命中：取出这一页并把它移到最新（`dict` 的插入序就是我们用的 LRU 序）。"""
        page = self._cache.pop(pid)
        self._cache[pid] = page
        return page

    def _write_page(self, page, blob: bytes | None = None) -> None:
        """写一页。`blob` 是调用方**已经算好**的 `_page_blob(page)`（热点路径传它，省掉一次全页
        编码）；不传就现算。"""
        if blob is None:
            blob = _page_blob(page)
        if len(blob) > PAGE_SIZE:
            raise ValueError(
                f"页 {page.page_id} 溢出：{len(blob)} > {PAGE_SIZE} 字节——order={self.order} "
                f"太大，或者键太长（一页能装多少由键长与 order 一起决定）")
        self._fh.seek(self._offset(page.page_id))
        self._fh.write(blob + b"\x00" * (PAGE_SIZE - len(blob)))
        # **先进文件、后进缓存**（顺序不许换）：缓存里因此永远是"盘上也已经是这一版"的页，淘汰只是
        # 丢一份副本。反过来先把页塞进缓存、再写盘，中途失败就会留下"内存里新、盘上旧"的页。
        self._remember(page)

    def _read_page(self, pid: int):
        # **页号先过门**：0 / 负数 / 超过 `npages` 都会让 seek 落到文件外（负偏移是 `OSError`、
        # 超界是"读不完整"），那是内部异常而不是"库坏了"。页指针是坏库最常见的一格。
        if not isinstance(pid, int) or isinstance(pid, bool) or not 1 <= pid <= self._npages:
            raise Corrupt(
                f"页号 {pid!r} 越界：这棵树只有 1..{self._npages} 页——某处的页指针坏了"
                f"（索引文件坏了，可从行段 rebuild_indexes() 重建）")
        if pid in self._cache:
            return self._touch(pid)             # 命中即"移到最新"，否则下一次淘汰会先扔掉热页
        self._fh.seek(self._offset(pid))
        blob = self._fh.read(PAGE_SIZE)
        if len(blob) != PAGE_SIZE:
            raise ValueError(
                f"页 {pid} 读不完整：只读到 {len(blob)} 字节，"
                f"应为 {PAGE_SIZE}——它指向了文件外（或者是半截的页文件）")
        kind, n, next_page, n_vals = _PAGE_HEAD.unpack_from(blob, 0)
        # 类型先认：不知道是叶子还是内部结点就不知道键条目是压过的还是整键（猜一个等于把坏页
        # 读成"垃圾但不报错"）。
        if kind not in (LEAF, INTERNAL):
            raise ValueError(f"页 {pid} 的类型字段是 {kind}，不认识（只认 0=叶子 1=内部）")
        if n > self.order:
            raise ValueError(
                f"页 {pid} 的页头坏了：它说这个结点有 {n} 个键，超过 order={self.order}")
        pos = _PAGE_HEAD.size
        keys, pos = _decode_keys(blob, pos, n, pid, compress=(kind == LEAF))
        if kind == LEAF:
            _need(pid, pos, n * _U16.size + n_vals * _U64.size, what="逐键计数与值")
            counts = []
            for _ in range(n):
                (count,) = _U16.unpack_from(blob, pos)
                pos += _U16.size
                counts.append(count)
            if sum(counts) != n_vals:
                raise ValueError(
                    f"页 {pid} 的值数与逐键计数不符：页头说 {n_vals} 个值，"
                    f"逐键加起来是 {sum(counts)} 个——这一页坏了")
            page = _LeafPage(pid)
            page.keys = keys
            page.next_page = next_page
            page.values = []
            for count in counts:
                values = []
                for _ in range(count):
                    (value,) = _U64.unpack_from(blob, pos)
                    pos += _U64.size
                    values.append(value)
                page.values.append(values)
        elif kind == INTERNAL:
            if n_vals != 0:
                raise ValueError(f"页 {pid} 是内部结点却有 {n_vals} 个值——页头坏了")
            # n 个键 ⇒ n+1 个孩子；先算总长度再读（孩子页号越多越容易读出页尾）
            _need(pid, pos, (n + 1) * _U64.size, what="孩子页号")
            page = _InternalPage(pid)
            page.keys = keys
            page.children = []
            for _ in range(n + 1):
                (child,) = _U64.unpack_from(blob, pos)
                pos += _U64.size
                page.children.append(child)
        # 解析完才进缓存：**没解析完的页不进缓存**（半截对象被淘汰掉是其次，被别人拿到才是事故）。
        self._remember(page)
        return page

    # ------------------------------------------------------------ 写

    def put(self, key, value) -> None:
        """插入 (key, value)。**重复键是常态**：同一个键下挂一个值列表。"""
        key = _check_key(key, where="B+ 树的键")
        value = _check_value(value)
        if self.root_page_id == 0:
            leaf = _LeafPage(self._alloc())
            self._write_page(leaf)                  # 先把页写出去（文件才会变长）
            self.root_page_id = leaf.page_id
            self._write_header()
        split = self._put(self.root_page_id, key, value)
        if split is not None:
            mid, right_pid = split
            new_root = _InternalPage(self._alloc())
            new_root.keys = [mid]                   # 叶子分裂复制上来的键：留着做路标
            new_root.children = [self.root_page_id, right_pid]
            self._write_page(new_root)
            self.root_page_id = new_root.page_id
            self._write_header()

    def _put(self, pid: int, key, value):
        """返回 None，或 (分出去的路标键, 新的右结点页号)。"""
        page = self._read_page(pid)
        if isinstance(page, _LeafPage):
            i = bisect.bisect_left(page.keys, key)
            appended = False
            if i < len(page.keys) and page.keys[i] == key:
                page.values[i].append(value)
            else:
                page.keys.insert(i, key)
                page.values.insert(i, [value])
                appended = i == len(page.keys) - 1     # 新键落在这一页的**最右端**
            blob = _page_blob(page)                    # 编码一次，判长度与写盘共用
            over_bytes = len(blob) > PAGE_SIZE
            if len(page.keys) > self.order or over_bytes:
                split = self._split_leaf(page, lean=over_bytes and appended)
                if split is not None:                   # 分裂里会把两半都写回
                    return split
            # 一条就装不下一页（或者只剩一条没得分）：让它走写盘那道门，由 `_write_page` 报"溢出"
            # ——**不静默加大 order，也不静默少写**。
                self._write_page(page, blob)
                return None
            self._write_page(page, blob)
            return None

        i = bisect.bisect_right(page.keys, key)
        split = self._put(page.children[i], key, value)
        if split is None:
            return None
        mid, right_pid = split
        page.keys.insert(i, mid)
        page.children.insert(i + 1, right_pid)
        blob = _page_blob(page)
        over_bytes = len(blob) > PAGE_SIZE
        if len(page.keys) > self.order or over_bytes:
            split = self._split_internal(
                page, lean=over_bytes and i == len(page.keys) - 1)
            if split is not None:
                return split
            self._write_page(page, blob)
            return None
        self._write_page(page, blob)                 # ← 父结点**必须**写回
        return None

    def _split_leaf(self, leaf: _LeafPage, *, lean: bool):
        """把叶子分成两页。`lean=True` ⇒ **右倾**（左页吃到 95% 的字节预算）。

        右倾的理由是"顺序插入"：按 key 升序装载时新键永远落在最右端，均衡分裂会把左页永久钉在
        50%（实测真实库里有 6 棵树就是这个填充率），右倾让顺序插入的填充率从 0.50 拉到 0.95。
        **只在新键确确实实落在最右端时才右倾**：随机插入时右倾会把左页填满、右页留空。返回
        (复制上去的路标键, 右页号)；**分成两页不可能**（这一页只有 1 条）时返回 `None`。"""
        k = self._split_point(leaf.keys, leaf.values, lean=lean)
        if k is None:
            return None
        right = _LeafPage(self._alloc())
        right.keys = leaf.keys[k:]
        right.values = leaf.values[k:]
        leaf.keys = leaf.keys[:k]
        leaf.values = leaf.values[:k]
        right.next_page = leaf.next_page
        leaf.next_page = right.page_id
        self._write_page(right)
        self._write_page(leaf)
        return right.keys[0], right.page_id          # **复制**上去（B+ 树的关键性质）

    def _split_internal(self, node: _InternalPage, *, lean: bool):
        k = self._split_point(node.keys, None, lean=lean)
        if k is None:
            return None
        up = node.keys[k]
        right = _InternalPage(self._alloc())
        right.keys = node.keys[k + 1:]
        right.children = node.children[k + 1:]
        node.keys = node.keys[:k]
        node.children = node.children[:k + 1]
        self._write_page(right)
        self._write_page(node)
        return up, right.page_id                     # **移动**上去（内部结点的键只是路标）

    def _split_point(self, keys, values, *, lean: bool):
        """分裂点 `k`：左页拿 `keys[:k]`（叶子连 `values[:k]`）。

        * `lean=True`：在**装得下**（≤ `_LEAN_BUDGET`）的前提下取**最大的 k**；
        * `lean=False`：取"两半字节最接近"的 k，**并列时取小 k**——让均匀键的分裂点落在
          `len // 2`（小 order 的既有形状不因这次改造而变）；一页只有 1 条 ⇒ 返回 `None`。
        * 两侧的字节**各自按"它自己作为一页"算**：右页的首键在左边时是被前缀压缩过的，搬成新页
          的首键要按整键重算——拿"总字节 − 左页"去估右页会少算"右页会不会溢出"。
        """
        n = len(keys)
        if n < 2:
            return None
        encode = _leaf_bytes if values is not None else (
            lambda ks, _vs: _internal_bytes(ks))

        def size(k: int) -> int:
            return encode(keys[:k], None if values is None else values[:k])

        if lean:
            best = 1
            lo, hi = 1, n - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                if size(mid) <= _LEAN_BUDGET:
                    best, lo = mid, mid + 1
                else:
                    hi = mid - 1
            return best

        # 均衡：`size(k)` 随 k 单调增、右侧单调减 ⇒ 二分找"左 ≤ 右"的最大 k，再在它和它右边一格
        # 之间挑"较大的一半更小"的那个（**并列取小 k** ⇒ 均匀键落在 len//2）。
        def right_of(k: int) -> int:
            return encode(keys[k:], None if values is None else values[k:])

        lo, hi = 1, n - 1
        cross = 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if size(mid) <= right_of(mid):
                cross, lo = mid, mid + 1
            else:
                hi = mid - 1
        best_k = None
        best_worst = None
        for k in (cross, cross + 1):
            if not 1 <= k <= n - 1:
                continue
            worst = max(size(k), right_of(k))
            if best_worst is None or worst < best_worst:
                best_k, best_worst = k, worst
        return best_k

    def delete(self, key, value) -> bool:
        """删掉 (key, value) 这一条。返回是否真的删到了。

        这个键没有值了 ⇒ 键本身也从叶子里去掉（否则范围扫描会扫出一个空键）。
        """
        key = _check_key(key, where="B+ 树的键")
        value = _check_value(value)
        if self.root_page_id == 0:
            return False
        found, path = self._find(self.root_page_id, key, [])
        if not found:
            return False
        page = self._read_page(path[-1])
        i = bisect.bisect_left(page.keys, key)
        if value not in page.values[i]:
            # **键在、值不在**：这不是"删掉了"，要如实返回 False。
            # （计划原文这里直接 `page.values[i].remove(value)`，于是 `delete()` 声称
            # 返回 bool，实际对一个不存在的值抛的是 ValueError。）
            return False
        page.values[i].remove(value)
        if not page.values[i]:
            page.keys.pop(i)
            page.values.pop(i)
        self._write_page(page)
        self._rebalance(path)
        return True

    def _find(self, pid: int, key, path: list):
        """从 `pid` 走到叶子。返回 (键在不在这棵树里, 根到叶子的页号路径)。"""
        page = self._read_page(pid)
        path.append(pid)
        if isinstance(page, _LeafPage):
            i = bisect.bisect_left(page.keys, key)
            return (i < len(page.keys) and page.keys[i] == key), path
        i = bisect.bisect_right(page.keys, key)
        return self._find(page.children[i], key, path)

    def _rebalance(self, path: list[int]) -> None:
        """自底向上修欠载：能借就借，借不到就合并。

        **功能上看不见**——不做它查询结果照样对（路标只是下界，删掉一个键只会让下界变松），树会
        退化成"一串几乎空的叶子"。所以它**只能靠叶子占用率**来测：`leaf_key_counts()` 是给它准备
        的读数。线 4 的 G7 记过一次同类事故：那条用例断言的是**树高**，而树高**恰好不变**。"""
        while len(path) > 1:
            child = self._read_page(path[-1])
            if len(child.keys) >= self._min:
                break
            parent = self._read_page(path[-2])
            idx = parent.children.index(path[-1])
            left = self._read_page(parent.children[idx - 1]) if idx > 0 else None
            right = (self._read_page(parent.children[idx + 1])
                     if idx + 1 < len(parent.children) else None)
            if left is not None and len(left.keys) > self._min:
                self._borrow_from_left(parent, idx, left, child)
                break
            if right is not None and len(right.keys) > self._min:
                self._borrow_from_right(parent, idx, child, right)
                break
            if left is not None:
                self._merge(parent, idx - 1)
            elif right is not None:
                self._merge(parent, idx)
            else:
                break
            path.pop()
        self._shrink_root()

    def _borrow_from_left(self, parent, idx: int, left, node) -> None:
        if isinstance(node, _LeafPage):
            node.keys.insert(0, left.keys.pop())
            node.values.insert(0, left.values.pop())
            parent.keys[idx - 1] = node.keys[0]      # 叶子：父结点的路标跟着换
        else:
            node.keys.insert(0, parent.keys[idx - 1])
            parent.keys[idx - 1] = left.keys.pop()
            node.children.insert(0, left.children.pop())
        self._write_page(left)
        self._write_page(node)
        self._write_page(parent)

    def _borrow_from_right(self, parent, idx: int, node, right) -> None:
        if isinstance(node, _LeafPage):
            node.keys.append(right.keys.pop(0))
            node.values.append(right.values.pop(0))
            parent.keys[idx] = right.keys[0]
        else:
            node.keys.append(parent.keys[idx])
            parent.keys[idx] = right.keys.pop(0)
            node.children.append(right.children.pop(0))
        self._write_page(right)
        self._write_page(node)
        self._write_page(parent)

    def _merge(self, parent, i: int) -> None:
        """把 children[i+1] 并进 children[i]，并从父结点里去掉那个路标。被并掉的那一页**留在文件里
        不再可达**（空间不回收，页数照算，所以文件长度自洽校验仍成立）。"""
        left = self._read_page(parent.children[i])
        right = self._read_page(parent.children[i + 1])
        if isinstance(left, _LeafPage):
            left.keys.extend(right.keys)
            left.values.extend(right.values)
            left.next_page = right.next_page
        else:
            left.keys.append(parent.keys[i])         # 内部结点合并要多带一个路标下来
            left.keys.extend(right.keys)
            left.children.extend(right.children)
        parent.keys.pop(i)
        parent.children.pop(i + 1)
        self._write_page(left)
        self._write_page(parent)

    def _shrink_root(self) -> None:
        """根只剩一个孩子 ⇒ 降一层（否则树会虚高）；根空了 ⇒ 回到空树。"""
        while self.root_page_id:
            root = self._read_page(self.root_page_id)
            if isinstance(root, _InternalPage) and len(root.children) == 1:
                self.root_page_id = root.children[0]
                self._write_header()
                continue
            if isinstance(root, _LeafPage) and not root.keys:
                self.root_page_id = 0
                self._write_header()
            return

    # ------------------------------------------------------------ 读

    def get(self, key) -> list:
        """这个键下的全部值（**副本**——调用方改它不该改到树的结构）。"""
        key = _check_key(key, where="B+ 树的键")
        page = self._descend(key)
        if page is None:
            return []
        i = bisect.bisect_left(page.keys, key)
        if i < len(page.keys) and page.keys[i] == key:
            return list(page.values[i])
        return []

    def range(self, low, high=None) -> list:
        """`[low, high)` 内的全部 (key, value)，按 key 升序；`high=None` 表示**无上界**。

        **走叶子链而不是每次从根下来**——这是 B+ 树把叶子串起来的全部意义（两种写法结果逐条相同，
        差别只在页读次数上）。**`high=None` 是显式的"一直到最后一个键"，不是"没给参数"**：
        `voteup_count > 100` 这种开区间在谓词语言里是常态，而"没有上界"曾经只能拿一个魔数顶替——
        选小了会**静默少返回行**（`10**18` 挡不住 19 位的 `src_id`：`_sort_key` 先比位数），选大了
        又没人能证明它真的够大。空区间请传 `high=low`。"""
        low = _check_key(low, where="范围下界的键")
        if high is not None:
            high = _check_key(high, where="范围上界的键")
        out: list = []
        for page in self._leaf_chain(self._leaf_for(low)):
            for k, values in zip(page.keys, page.values):
                if k < low:
                    continue
                if high is not None and k >= high:
                    return out
                out.extend((k, value) for value in values)
        return out

    def _descend(self, key):
        """找到该放 `key` 的那一页叶子（空树返回 None）。**页指针成环 ⇒ `Corrupt`，不挂死**：坏
        索引可以让孩子页号指回自己/祖先，而"一直往下走"是死循环（复审实测：8 秒不返回）。"""
        if self.root_page_id == 0:
            return None
        pid = self.root_page_id
        seen: set[int] = set()
        while True:
            if pid in seen:
                raise Corrupt(
                    f"下行时页 {pid} 又出现了：这棵树的页指针成环（孩子指回自己/祖先）"
                    f"——索引文件坏了，可从行段 rebuild_indexes() 重建")
            seen.add(pid)
            page = self._read_page(pid)
            if isinstance(page, _LeafPage):
                return page
            pid = page.children[bisect.bisect_right(page.keys, key)]

    def _leaf_for(self, key) -> int:
        """`range` 的起点：`low` 该落在哪一页叶子上。空树返回 0。页指针成环的判据同 `_descend`。"""
        if self.root_page_id == 0:
            return 0
        pid = self.root_page_id
        seen: set[int] = set()
        while True:
            if pid in seen:
                raise Corrupt(
                    f"下行时页 {pid} 又出现了：这棵树的页指针成环（孩子指回自己/祖先）"
                    f"——索引文件坏了，可从行段 rebuild_indexes() 重建")
            seen.add(pid)
            page = self._read_page(pid)
            if isinstance(page, _LeafPage):
                return pid
            pid = page.children[bisect.bisect_right(page.keys, key)]

    # ------------------------------------------------------------ 读数

    def _leftmost_leaf(self) -> int:
        """叶子链的起点页号；空树返回 0。孩子页号成环 ⇒ `Corrupt`（同 `_descend`）。"""
        if self.root_page_id == 0:
            return 0
        pid = self.root_page_id
        seen: set[int] = set()
        while True:
            if pid in seen:
                raise Corrupt(
                    f"找最左叶子时页 {pid} 又出现了：这棵树的页指针成环"
                    f"——索引文件坏了，可从行段 rebuild_indexes() 重建")
            seen.add(pid)
            page = self._read_page(pid)
            if isinstance(page, _LeafPage):
                return pid
            pid = page.children[0]

    def _leaf_chain(self, pid: int):
        """从 `pid` 沿叶子链逐个产出叶子页（`pid == 0` 就结束）。

        `range` / `leaf_key_counts` / `stats` 三处读的都是这条链，所以只有这一处判断"链上出现内部
        结点"——那说明链坏了（合并时漏改 `next_page`）。**`next_page` 成环 ⇒ `Corrupt`，不挂死**。"""
        seen: set[int] = set()
        while pid:
            if pid in seen:
                raise Corrupt(
                    f"叶子链上的页 {pid} 又出现了：`next_page` 成环（链指回自己/更早的页）"
                    f"——索引文件坏了，可从行段 rebuild_indexes() 重建")
            seen.add(pid)
            page = self._read_page(pid)
            if not isinstance(page, _LeafPage):
                raise ValueError(
                    f"叶子链上的页 {pid} 不是叶子——链断了（内部结点不该出现在这条链上）")
            yield page
            pid = page.next_page

    def leaf_key_counts(self) -> list[int]:
        """沿叶子链读每一页的键数（`range` 走的就是这条链）。**这是 `_rebalance` 唯一的可观测
        形式**：不做再平衡时结果一条不差，只有"有些叶子几乎空了"能看出来（线 4 的 G7）。
        """
        return [len(page.keys) for page in self._leaf_chain(self._leftmost_leaf())]

    def leaf_usage(self) -> list[int]:
        """沿叶子链读每一页**按页格式占用的字节数**（不含页尾补零）。

        填充率的分子就是它：`sum(leaf_usage()) / (len(...) * PAGE_SIZE)`。**不能拿"键数 / order"
        当填充率**——`order` 现在只是条数上限（255），真实页在 ~65–95 条时就按字节满了，那个比值
        衡量的是"order 定得多大"。"""
        return [_page_bytes(page)
                for page in self._leaf_chain(self._leftmost_leaf())]

    def stats(self) -> dict:
        """树高、结点数、叶子键数范围、条目数——与内存版 `btree.py` 的读数同名同义。"""
        counts = self.leaf_key_counts()
        entries = sum(len(values) for page in self._leaf_chain(self._leftmost_leaf())
                      for values in page.values)
        leaves = len(counts)
        nodes = 0
        height = 0
        stack = [(self.root_page_id, 1)] if self.root_page_id else []
        seen: set[int] = set()
        while stack:
            pid, depth = stack.pop()
            if pid in seen:              # 页指针成环：遍历不挂死（与 `_descend` 同一条）
                raise Corrupt(
                    f"统计结点时页 {pid} 又出现了：这棵树的页指针成环"
                    f"——索引文件坏了，可从行段 rebuild_indexes() 重建")
            seen.add(pid)
            nodes += 1
            height = max(height, depth)
            page = self._read_page(pid)
            if isinstance(page, _InternalPage):
                stack.extend((child, depth + 1) for child in page.children)
        return {
            "order": self.order,
            "height": height,
            "nodes": nodes,
            "entries": entries,
            "leaves": leaves,
            "leaf_keys_min": min(counts) if counts else 0,
            "leaf_keys_max": max(counts) if counts else 0,
            "npages": self._npages,
        }

    # ------------------------------------------------------------ 提交

    def fsync(self) -> None:
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        if not self._fh.closed:
            self.fsync()
            self._fh.close()


def _check_key(key, *, where: str) -> tuple:
    """键必须是**非空的字符串元组**（`list` 也收下——它与元组是同一个键）。"""
    if key is None:
        raise ValueError(f"{where} 不能是 None（它不是一个键）")
    if isinstance(key, (tuple, list)):
        if not key:
            raise ValueError(f"{where} 不能是空元组（空键不是谁的身份）")
        if all(isinstance(part, str) for part in key):
            return tuple(key)
    raise ValueError(
        f"{where} 必须是短字符串元组（`EntityKey.as_tuple()` 的产物），"
        f"收到 {type(key).__name__}：{key!r}")


def _check_value(value, *, where: str = "值") -> int:
    """值是 u64：索引里存的是 row_id / 页号一类的东西。**bool 不是 id。**"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}必须是整数，收到 {type(value).__name__}：{value!r}")
    if not 0 <= value < _MAX_VALUE:
        raise ValueError(f"{where}超出 u64 的范围：{value!r}")
    return value


def _key_blob(key) -> bytes:
    """把一个字符串元组编成"整键字节"：`[u16 段数]` + 每段 `[u16 长度][UTF-8]`。

    **唯一的压缩**：与**上一段**完全相同的段只写 `u16 0xFFFF`——索引键
    `(kind, 值的保序形式, src_id)` 在 `src_id`/主键树上恰好是"同一个 32 B 写两遍"（真库
    `user.src_id`：78 B → 44 B）。不相邻的重复**不去重**：它不省字节。
    """
    parts = list(key)
    if not parts:
        raise ValueError("键不能是空元组（空键不是谁的身份）")
    if len(parts) > 0xFFFF:
        raise ValueError(f"键有 {len(parts)} 段，超过 u16 段数能表示的范围")
    out = bytearray(_U16.pack(len(parts)))
    previous = None
    for index, part in enumerate(parts):
        if previous is not None and part == previous:
            out += _U16.pack(_SEGMENT_REPEAT)
            continue
        encoded = part.encode("utf-8")
        if len(encoded) > _MAX_SEGMENT:
            raise ValueError(
                f"键的第 {index + 1} 段有 {len(encoded)} 字节：单段上限是 "
                f"{_MAX_SEGMENT}（0xFFFF 留作『与上一段相同』的标记）")
        out += _U16.pack(len(encoded)) + encoded
        previous = part
    return bytes(out)


def _blob_to_key(blob: bytes, pid: int) -> tuple:
    """`_key_blob` 的逆。坏字节在**读**的时候就报错并指出页号，不返回半个键。"""
    if len(blob) < _U16.size:
        raise Corrupt(f"页 {pid} 里的键连段数都读不出来：{blob[:40]!r}")
    (count,) = _U16.unpack_from(blob, 0)
    if count == 0:
        raise Corrupt(f"页 {pid} 里的键是 0 段（空键不是谁的身份）")
    pos = _U16.size
    parts: list[str] = []
    previous = None
    for index in range(count):
        if pos + _U16.size > len(blob):
            raise Corrupt(
                f"页 {pid} 里的键第 {index + 1} 段连长度前缀都越过了键边界")
        (length,) = _U16.unpack_from(blob, pos)
        pos += _U16.size
        if length == _SEGMENT_REPEAT:
            if previous is None:
                raise Corrupt(
                    f"页 {pid} 里的键第 {index + 1} 段是『与上一段相同』，而它没有上一段")
            parts.append(previous)
            continue
        if pos + length > len(blob):
            raise Corrupt(
                f"页 {pid} 里的键第 {index + 1} 段说它长 {length} 字节，越过了键边界")
        try:
            text = blob[pos: pos + length].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise Corrupt(
                f"页 {pid} 里的键第 {index + 1} 段不是合法的 UTF-8："
                f"{blob[pos: pos + min(length, 40)]!r}") from exc
        parts.append(text)
        previous = text
        pos += length
    if pos != len(blob):
        raise Corrupt(
            f"页 {pid} 里的键多出 {len(blob) - pos} 字节（段数与字节数不符）——这一页坏了")
    return tuple(parts)


def _encode_keys(keys, *, compress: bool) -> bytes:
    """把一页的键编成键区。`compress=True` 只给**叶子**用（内部结点的分隔键不压）。

    每条的字节数：整键 `[u16 0x8000|整键字节数]` + 整键；压缩 `[u16 后缀字节数]` +
    `[u8 共享前缀字节数]` + 后缀 ⇒ 压缩条目**不会比整键条目大**。**`compress` 没有默认值**：
    猜错就是格式混写（D-39 的"不许猜混格式"）。
    """
    out = bytearray()
    previous = b""
    for key in keys:
        blob = _key_blob(key)
        if len(blob) > _MAX_KEY_BLOB:
            # 这是**调用方给的键太长**（写入口的校验），不是盘上的坏数据 ⇒ ValueError
            raise ValueError(
                f"键太长（整键 {len(blob)} 字节，上限 {_MAX_KEY_BLOB}）："
                f"B+ 树的键必须是短字符串元组")
        prefix = 0
        if compress and previous:
            limit = min(len(previous), len(blob), _MAX_PREFIX)
            while prefix < limit and previous[prefix] == blob[prefix]:
                prefix += 1
        if prefix:
            out += _U16.pack(len(blob) - prefix) + bytes((prefix,)) + blob[prefix:]
        else:
            out += _U16.pack(_FULL_KEY | len(blob)) + blob
        previous = blob
    return bytes(out)


def _decode_keys(blob: bytes, pos: int, n: int, pid: int, *,
                 compress: bool):
    """从页里读回 `n` 个键；`compress` 必须与写它的那一层一致（**必填，无乐观默认**）。

    叶子：页内前缀压缩（前缀基 = 同页上一个键的整键），且**第 1 个键必须是整键**（一条"前缀 0 +
    全长后缀"的压缩条目解码结果也对，但那是混格式）。内部结点：整键，**读到压缩条目就报
    `Corrupt`**——按"猜"读就是"垃圾键不报错"。
    """
    keys = []
    previous = b""
    for index in range(n):
        if pos + _U16.size > len(blob):
            raise Corrupt(f"页 {pid} 的第 {index + 1} 个键连长度前缀都越过了页边界")
        (raw,) = _U16.unpack_from(blob, pos)
        pos += _U16.size
        if raw & _FULL_KEY:
            length = raw & _MAX_KEY_BLOB
            if pos + length > len(blob):
                raise Corrupt(
                    f"页 {pid} 的第 {index + 1} 个键说它长 {length} 字节，越过了页边界")
            key_blob = blob[pos: pos + length]
            pos += length
        else:
            if not compress:
                raise Corrupt(
                    f"页 {pid} 是内部结点，但它的第 {index + 1} 个键是前缀压缩条目"
                    f"（内部结点的分隔键必须是整键）——这一页坏了，或者格式被混着写了")
            if index == 0:
                raise Corrupt(
                    f"页 {pid} 的叶子第 1 个键是前缀压缩条目：叶子首键没有「上一个键」可压，"
                    f"它必须是整键——这一页坏了，或者格式被混着写了")
            if pos >= len(blob):
                raise Corrupt(
                    f"页 {pid} 的第 {index + 1} 个键缺共享前缀字节，越过了页边界")
            prefix = blob[pos]
            pos += 1
            if prefix > len(previous):
                raise Corrupt(
                    f"页 {pid} 的第 {index + 1} 个键说它与上一个键共享 {prefix} 字节前缀，"
                    f"而上一个键只有 {len(previous)} 字节")
            if pos + raw > len(blob):
                raise Corrupt(
                    f"页 {pid} 的第 {index + 1} 个键的后缀有 {raw} 字节，越过了页边界")
            key_blob = previous[:prefix] + blob[pos: pos + raw]
            pos += raw
        keys.append(_blob_to_key(key_blob, pid))
        previous = key_blob
    return keys, pos
