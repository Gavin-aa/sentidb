"""CSR（压缩稀疏行）邻接：**条目是边号**，出/入各一份。

## 为什么是 CSR 而不是指针链

追加式存储下指针链要**就地改**（插入一条边要改两个节点的指针），而就地改与
"追加 + 墓碑"这个模式冲突。CSR 是**批构建**的——它正好落在"封存时构建派生结构"
这个既有模式上（向量段的 `.ids` 就是这么建的，spec §5.3 也把两者并排写）。

## 形状（逐字对着 spec §5.3）

    node_ids: 升序去重的节点号（i64）
    entries:  按 (节点, 边号) 升序排好的**边号**数组（i64）
    offsets:  长度 = 节点数 + 1；节点 k 的条目是 entries[offsets[k]:offsets[k+1]]

**条目存边号，不存邻居 id**——这是与计划 Task 6 Step 2 样例的实质差别（见计划的 G109）：
spec §5.3 把 CSR 写成"按 src/dst 排序的**边号** + 偏移数组"，而计划样例存的是邻居 id。
边号严格更强：邻居 id 丢掉了 `kind`（同一条边是"关注"还是"拉黑"就分不出来了），
而两个只有 `kind` 不同的平行边在邻居值里长得一模一样（`sorted(set(...))` 那种写法
会把其中一条**静默**吃掉）。存边号还让"这一条目指向哪条边"可以被逐条对拍
（`test_the_csr_matches_the_edge_segment_row_by_row`）。

**offsets 必须单调不减**——不单调的话二分查找会返回错误区间，而那种错表现为
"某些节点的邻居少了几条"，一条错都不报。构造与解码**两处**都验它。

## 一份解不出来的东西（如实写下）

文件里存的是"条目 + 偏移"，**不是"条目 + 每个条目属于谁"**——每条条目属于哪个节点是
由 offsets 反推的。所以一份被**伪造**的 offsets（切片仍然升序、总长度也对）可以把
条目划到错的节点名下，本模块察觉不了。本模块能验的是结构：节点号严格升序、
offsets 首尾与条目数自洽、切片内部边号升序。要挡住伪造必须给文件加校验和，
那会改格式（`segment_kind` 钉的就是 `.out` / `.in` 这两个后缀）。这条留给
"派生结构要不要校验和"的后续裁定。
"""
from __future__ import annotations

import bisect
import struct

#: 文件魔数。**必须有**：一份被别的什么东西覆盖过的文件不能读成"一个空 CSR"
#: （空 CSR 是合法状态，两者必须分得开——它与行段"没有文件头"的裁定相反，
#: 因为行段的载荷自带 JSON 语法，而这里全是定长整数，没有任何自证结构）。
MAGIC = b"CSR1"

#: 头：魔法 + 节点数 + 条目数。后面依次是节点号数组、条目数组、偏移数组，全部 i64。
_HEADER = struct.Struct("<4sII")
_I64 = struct.Struct("<q")


def checked_int(value, *, where: str) -> int:
    """节点号 / 边号 / `kind` 的类型校验。**构造、查询、解码三条路共用这一处。**

    顺序是刻意的（仓库规矩第 2 条）：**`None` 先于类型校验**——`None` 落进
    `isinstance` 分支会得到一句"必须是整数"，而真正该说的是"没有这个值"。
    `bool` 单独挡：`isinstance(True, int)` 为真，静默当 1 会让 `of(True)` 悄悄查了
    节点 1（与 `identity` / `row_segment` / `BTreeFile` 同一条裁定）。
    """
    if value is None:
        raise ValueError(f"{where}不能是 None（None 不是 0，也不是一个合法取值）")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}必须是整数，收到 {type(value).__name__}：{value!r}")
    return value


def checked_i64(value: int, *, where: str) -> int:
    """边段/CSR 里的整数都是 i64。超出范围**当场报错**（不是抛 `struct.error`）。"""
    if not -(2**63) <= value < 2**63:
        raise ValueError(f"{where} = {value} 超出 i64 的范围（-2^63 … 2^63-1）")
    return value


def _pair_of(item, *, where: str) -> tuple:
    """`(节点, 边号)` 必须是恰好两个元素的 `tuple`/`list`。

    字符串是序列：`tuple("ab")` 会**静默**给出 `('a', 'b')`（凭空造出一条条目），
    这与 G104 裁定三里"复合键只接受恰好两个元素的序列"是同一条裁定。
    """
    if isinstance(item, (tuple, list)):
        if len(item) == 2:
            return item[0], item[1]
        raise ValueError(f"{where}必须是 (节点, 边号) 两个元素，收到 {len(item)} 个：{item!r}")
    raise ValueError(
        f"{where}必须是 (节点, 边号) 元组，收到 {type(item).__name__}：{item!r}"
        f"（字符串会被逐字符拆开，那不叫一条条目）")


class CSR:
    """一个方向的邻接索引。**条目是边号**（见模块 docstring 的形状一节）。"""

    def __init__(self, node_ids, entries) -> None:
        """从 `(节点, 边号)` 列表构建。`node_ids` 是**允许出现**的全部节点。

        传进来的 `entries` 会被排序，**不改动入参**。条目引用的节点不在 `node_ids` 里
        ⇒ **当场报错**：计划样例把这种条目留在 `neighbors` 数组里、而 offsets 又数不到它，
        于是它**静默**从邻接里消失（那些边还在边段里，只是谁都查不到）。
        """
        seen_nodes = set()
        for node in node_ids:
            seen_nodes.add(checked_i64(checked_int(node, where="CSR 的节点号"),
                                       where="CSR 的节点号"))
        self.node_ids = sorted(seen_nodes)

        declared = set(self.node_ids)
        pairs: list[tuple[int, int]] = []
        seen_entries: set[tuple[int, int]] = set()
        for item in entries:
            node, edge_id = _pair_of(item, where="CSR 的条目")
            node = checked_i64(checked_int(node, where="CSR 条目的节点号"), where="CSR 条目的节点号")
            edge_id = checked_i64(checked_int(edge_id, where="CSR 条目的边号"), where="CSR 条目的边号")
            if node not in declared:
                raise ValueError(
                    f"CSR 的条目引用了没声明的节点 {node}（声明的节点是 "
                    f"{self.node_ids[:8]}{'…' if len(self.node_ids) > 8 else ''}）——"
                    f"留着它的话，offsets 数不到这一条，它会从邻接里静默消失")
            if edge_id < 0:
                raise ValueError(f"CSR 的边号不能是负数：{edge_id}")
            if (node, edge_id) in seen_entries:
                raise ValueError(
                    f"同一条边（边号 {edge_id}）在节点 {node} 下出现了两次——"
                    f"邻接里它会被数成两条边，而边段里只有一条")
            seen_entries.add((node, edge_id))
            pairs.append((node, edge_id))
        pairs.sort()                              # 按 (节点, 边号) 升序
        self.entries = [edge_id for _node, edge_id in pairs]
        self.offsets = self._offsets_of(pairs)
        self._check_shape(self.node_ids, self.entries, self.offsets)

    # ------------------------------------------------------------ 构造

    def _offsets_of(self, pairs: list[tuple[int, int]]) -> list[int]:
        """按节点升序走一遍排好序的条目，逐节点记下边界。

        **按 `node_ids` 数**才是对的：节点顺序与条目顺序是两件事，
        计划样例那种"邻居数组装全部条目、offsets 只数声明过的节点"会让两者错位。
        """
        offsets = [0]
        i = 0
        for node in self.node_ids:
            while i < len(pairs) and pairs[i][0] == node:
                i += 1
            offsets.append(i)
        assert offsets[-1] == len(pairs), (
            f"offsets 数到 {offsets[-1]}，条目有 {len(pairs)} 条——有条目没归到任何节点")
        return offsets

    @staticmethod
    def _check_shape(node_ids: list[int], entries: list[int], offsets: list[int]) -> None:
        """结构自洽。**构造与解码两处都过它**（解码那份可能来自盘上的坏文件）。

        参数三个都显式传：构造路径上 `self.offsets` 还没赋上，
        从 `self` 读会让这段校验在构造时自己炸——那比它要防的错更难查。
        """
        if len(offsets) != len(node_ids) + 1:
            raise ValueError(
                f"CSR 的 offsets 长度是 {len(offsets)}，应该是节点数 + 1 = "
                f"{len(node_ids) + 1}")
        if offsets[0] != 0:
            raise ValueError(f"CSR 的 offsets[0] 是 {offsets[0]}，必须是 0")
        if offsets[-1] != len(entries):
            raise ValueError(
                f"CSR 的 offsets 末项是 {offsets[-1]}，条目数是 {len(entries)}——"
                f"两者不符时二分查找会返回错误区间")
        for a, b in zip(offsets, offsets[1:]):
            if a > b:
                raise ValueError(
                    f"CSR 的 offsets 不单调（{a} 后面是 {b}）——"
                    f"不单调的话二分查找会返回错误区间，表现为『某些节点的邻居少了几条』，"
                    f"而一条错都不报")
        for a, b in zip(node_ids, node_ids[1:]):
            if a >= b:
                raise ValueError(
                    f"CSR 的节点号不是严格升序的（{a} 后面是 {b}）——"
                    f"二分查找会取到错的一段")
        for k, node in enumerate(node_ids):
            block = entries[offsets[k]: offsets[k + 1]]
            for a, b in zip(block, block[1:]):
                if a >= b:
                    raise ValueError(
                        f"CSR 节点 {node} 的边号不是升序的（{a} 后面是 {b}）——"
                        f"同一份边集重建出来的字节会不稳定")

    # ------------------------------------------------------------ 查

    def of(self, node: int) -> list[int]:
        """节点 `node` 的条目（**边号的副本**）。没声明的节点 ⇒ `[]`。

        返回的是**副本**：调用方 `pop()`/`sort()` 一下不能改到索引本身。
        """
        value = checked_i64(checked_int(node, where="CSR 查询的节点号"), where="CSR 查询的节点号")
        k = bisect.bisect_left(self.node_ids, value)
        if k >= len(self.node_ids) or self.node_ids[k] != value:
            return []
        return self.entries[self.offsets[k]: self.offsets[k + 1]]

    @property
    def n_entries(self) -> int:
        """条目总数（= 这个方向上的边数，**重复的平行边各算一条**）。"""
        return len(self.entries)

    def __len__(self) -> int:
        """节点数（含"声明了但一条边都没有"的节点）。"""
        return len(self.node_ids)

    # ------------------------------------------------------------ 编解码

    def to_bytes(self) -> bytes:
        """落盘用的字节。**同一边集 → 同一串字节**（重建与封存必须逐字节相同）。"""
        out = bytearray(_HEADER.pack(MAGIC, len(self.node_ids), len(self.entries)))
        out += b"".join(_I64.pack(node) for node in self.node_ids)
        out += b"".join(_I64.pack(edge_id) for edge_id in self.entries)
        out += b"".join(_I64.pack(offset) for offset in self.offsets)
        return bytes(out)

    @classmethod
    def from_bytes(cls, data: bytes, *, where: str = "CSR") -> "CSR":
        """从字节解出来。**任何结构上的不自洽都当场报错**（不返回一个"能用一半"的索引）。

        报错而不是"当成空索引"：空索引与"坏索引"看起来一样（都查不到东西），
        而前者会让"这一列/这个节点没有邻居"这句话变成假的。
        """
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ValueError(f"{where} 的内容必须是字节，收到 {type(data).__name__}")
        blob = bytes(data)
        if len(blob) < _HEADER.size:
            raise ValueError(f"{where} 连头都不完整：只有 {len(blob)} 字节")
        magic, n_nodes, n_entries = _HEADER.unpack(blob[:_HEADER.size])
        if magic != MAGIC:
            raise ValueError(
                f"{where} 的魔数不对（读到 {magic!r}）——这不是一份 CSR，"
                f"或者它被别的东西覆盖过")
        expected = _HEADER.size + (n_nodes + n_entries + n_nodes + 1) * _I64.size
        if len(blob) != expected:
            raise ValueError(
                f"{where} 的长度是 {len(blob)} 字节，按头里的 {n_nodes} 个节点、"
                f"{n_entries} 条条目算应该是 {expected}——文件被截断或者头不对")
        at = _HEADER.size
        node_ids = [_I64.unpack_from(blob, at + i * _I64.size)[0] for i in range(n_nodes)]
        at += n_nodes * _I64.size
        entries = [_I64.unpack_from(blob, at + i * _I64.size)[0] for i in range(n_entries)]
        at += n_entries * _I64.size
        offsets = [_I64.unpack_from(blob, at + i * _I64.size)[0] for i in range(n_nodes + 1)]

        obj = cls.__new__(cls)
        obj.node_ids = node_ids
        obj.entries = entries
        obj.offsets = offsets
        for edge_id in entries:
            if edge_id < 0:
                raise ValueError(f"{where} 里有负数边号 {edge_id}（边号从 0 起）")
        try:
            cls._check_shape(node_ids, entries, offsets)
        except ValueError as exc:
            raise ValueError(f"{where} 的结构不自洽：{exc}") from None
        return obj
