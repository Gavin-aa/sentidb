"""两级状态名：`state_tag`（提交点级，便宜）与 `content_digest`（内容级，硬）—— D-94。

## 为什么需要一个新模块，而不是往 `mm-info` 再加一行

`store_id` 是 `sha256(绝对路径)[:12]`（D-49），它答的是「**哪个库**」：换目录就换身份
（06 的 E1：同一份库拷到三个位置 ⇒ 三个身份），同一路径换库不换身份（D-65 已登记）。
它在**权限**那件事上是对的（`app.db` 只按它过滤 workspace / request），在**可复现**
那件事上是错的——可复现要的是「**这批复用字节**」，与它放在哪个盘上无关。

所以这里**新增**一个按内容算的名字，两者并存、各答一句：

```
store_id       —— 哪个库（权限用；换目录即换身份）
state_tag      —— 提交点是同一个形状吗（O(文件数)，便宜，**不证明内容**）
content_digest —— 已提交字节逐字节相同吗（O(已提交字节)，硬）
```

**`store_id` 不参与可复现判定**（06 的 C7）：交付 = 换目录 = 换 `store_id`，
让它参与，每一次交付都会被判「不同」。本模块的函数一个字节都不读路径。

## 两级不是「以后再说」，是因为它们证明的事不一样

`state_tag` 证明的是「**两份库的提交点是同一个形状**」：同一批文件、同样的长度表、
同一个 head。它**不证明内容相同**——06 的 E5 就是现场：`answer.rows` 里改一个字节
（行数、文件长度、JSON 合法性、UTF-8 全不变），`lengths` 与这份标记**逐字不变**。
这句话必须印在那个读数旁边，否则这个标签迟早被当成指纹用（`STATE_TAG_CAVEAT` 就是
给 C1 抬头准备的**唯一那句**文案）。

`content_digest` 证明的是「**两份库的已提交字节逐字节相同**」。它不证明「结果相同」
（那要 `method_digest`，在 CLI 那一层），也不证明「库里的向量真是这个模型算的」——
06 §4.2 把这两件事分开写，不许互相冒充。

## 覆盖面与覆盖不到的地方（口径写在纸面上）

覆盖 = `commit.json` 的 `lengths` 的**每一个键** ∪ `{"schema.json"}`：

* `lengths` 里有什么就覆盖什么（真库 12 个键：6 个 `.rows`、`vectors.ids` /
  `vectors.seg`、`nodes.map`、`follow.edges`、`versions.log` / `versions-by-key.tsv`、
  `commits.log`）。`.del`（墓碑）也在 `lengths` 里，所以墓碑状态进摘要。
* **`schema.json` 进来**的理由：它记着列集与二级索引声明，后者会改变 `verify()` 的
  结构口径与查询计划，两份「字节相同、声明不同」的库不是同一个状态。它建库后冻结
  （`create()` 是唯一合法写入时机）⇒ 并进来没有「摘要随运行时变」的风险。
* **不进**：`idx-*.btree`（派生，`_index_if_present` 允许没有）、CSR `.out` / `.in`
  （派生，可由 `.edges` 重建）、`SNAPSHOT.json`（它是「怎么打开」的标记，不是数据）。
  代价照实登记：**一份快照（不拷派生索引）与源库同指纹**。这是对的（派生索引丢了
  不影响答案），但它也意味着 `content_digest` 相同**不**蕴含「两边体检读数相同」——
  快照必然报 `index:*` 缺口（D-73）。

## 每份文件读多少个字节：「前 `lengths[name]` 字节」

不是「整个文件」也不是「前 N 字节常量」：

* 比 `lengths[name]` **长**（孤儿尾巴，崩在一笔提交中间）⇒ 只读前 `lengths[name]`
  字节，**不报错**（这是一个合法状态，`_recover` 会把它截掉，但摘要不该等它被截）；
* 比 `lengths[name]` **短**或整份不存在，而提交点说它有 ⇒ `Corrupt`（退 4）。
  不许按「读到多少算多少」处理：那会让一份**丢了字节**的库与另一份**内容不同**的库
  给出同一种读数，而两者的处置完全不同（前者要重建，后者只是另一份数据）。
  （这与 `_recover` 的 `want = lengths.get(name, 0)` 是两件事：那是「允许它不存在」，
  这是「你敢说它是这个状态就必须有它」。）

## 算法串必须随读数一起输出（06 的 C3）

`STATE_TAG_ALGO` / `CONTENT_DIGEST_ALGO` 是公开常量：换了算法，旧档案要被判
「**不可比**」而不是「不同」。摘要位数是 16（06 §4.1 的 `[:16]`）：它是指纹不是加密，
64 位足够回答「这两份是不是同一批字节」，而全量 256 位印在抬头里没人读。

## 这里**没有**、也不该有的东西

* 不读 `store_id`、不读绝对路径（见上）。
* 不写盘、不取锁、不改任何文件（`report` 模式打开的快照上照样能跑）。
* 不缓存：摘要是「这一次盘上的字节」的读数，缓存它就要回答「什么时候失效」，
  而那正是它要证明的东西。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sentidb.storage.segment_kind import Corrupt

#: `state_tag` 的算法串（**随读数一起输出**：换了算法，旧档案该判「不可比」）。
STATE_TAG_ALGO = "sha256/commit/1"
#: `content_digest` 的算法串（同上）。
CONTENT_DIGEST_ALGO = "sha256/bytes+schema/1"
#: `state_tag` 旁边**必须**印的那句话（C1 抬头的第 3 行用它逐字，别再手写一份）。
STATE_TAG_CAVEAT = ("提交点级：head + 文件长度表；**不证明内容**"
                    "——要内容级请看 content_digest")
#: 摘要的位数（16 = 06 §4.1 的 `[:16]`）。
DIGEST_DIGITS = 16
#: 不进 `lengths`、但必须进内容摘要的那一份元信息。
SCHEMA_NAME = "schema.json"


def _short(hexadecimal: str) -> str:
    """完整 sha256 → 指纹（16 位）。**只有这一处**决定"印几位"。"""
    return hexadecimal[:DIGEST_DIGITS]


def state_tag(store) -> str:
    """提交点级状态标记（`sha256/commit/1`，16 位）。

    算的是 `sha256(canonical_json({format_version, head, next_seq, vector_dim,
    committed_rows, lengths}))`：一次 `commit.json` 读 + 一次排序，真库实测 < 1 ms。

    **它不证明内容**：`lengths` 只记「每个文件有多少字节」，改一个字节长度不变
    （06 的 E5：`Q`→`R`，行数/长度/JSON/UTF-8 全不变）⇒ 这份标记**逐字不变**。
    这句话不许省：省掉的后果是这个标签被当成指纹用，而它恰好在该红的地方绿。
    需要内容级请用 `content_digest()`（O(已提交字节)）。

    ⚠️ **`store_id` 不参与**（06 的 C7）：这里只读 `store.commit_point`，
    一个字节都不读 `store.path`——同一份库拷到别处，标记必须相同。
    """
    point = store.commit_point
    body = {"format_version": point["format_version"],
            "head": point["head"],
            "next_seq": point["next_seq"],
            "vector_dim": point["vector_dim"],
            "lengths": dict(sorted(point["lengths"].items())),
            "committed_rows": dict(sorted(point["committed_rows"].items()))}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    return _short(hashlib.sha256(canonical.encode("utf-8")).hexdigest())


def _read_prefix(path: Path, want: int, *, name: str) -> bytes:
    """读 `path` 的**前 `want` 字节**；短了/没了 ⇒ `Corrupt`（口径见模块文档）。"""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        raise Corrupt(
            f"CORRUPT：提交点说 {name} 有 {want} 字节，而盘上没有这个文件（{path}）——"
            f"「你敢说它是这个状态就必须有它」，不许按 0 字节算："
            f"那会让一份丢了字节的库与另一份内容不同的库给出同一种读数") from None
    if size < want:
        raise Corrupt(
            f"CORRUPT：提交点说 {name} 有 {want} 字节，盘上只有 {size} 字节——"
            f"读取一律按提交点切片，短了就是「这一版不完整」，不是「读到多少算多少」")
    with open(path, "rb") as handle:
        data = handle.read(want)
    if len(data) != want:                       # 读的同一刻被截断（并发写）⇒ 也说清
        raise Corrupt(
            f"CORRUPT：{name} 在读取过程中变短了（要 {want} 字节，读到 "
            f"{len(data)} 字节）——这一份库正被另一个人写着，读数不是任何一个状态")
    return data


def content_readout(store) -> dict:
    """内容级读数：`{state_digest, algorithm, bytes_hashed}`（一趟读完）。

    为什么要有这个"整份读数"的入口：抬头上要同时印**指纹**与**它盖住了多少字节**
    （C1 第 3 行的口径是「指纹 + 算法 + 字节数」）。只给 `content_digest()` 的话，
    调用方要么再读一遍所有文件去数字节，要么就把字节数写死在文案里——两种都会
    迟早与指纹对不上。

    `bytes_hashed` 的口径：**真的喂进 sha256 的字节数**（`lengths` 前缀之和 +
    `schema.json` 的整份大小）。真库实测 3,088,505 B（`lengths` 3,086,664 + schema 1,841）。
    """
    lengths = store.commit_point["lengths"]
    names = sorted(set(lengths) | {SCHEMA_NAME})
    digest = hashlib.sha256()
    total = 0
    root = Path(store.path)
    for name in names:
        want = lengths.get(name)
        path = root / name
        if want is None:
            # 只有 `schema.json` 走这一支：它不在 `lengths` 里（不是追加式投影），
            # 长度就是它自己的字节数。文件不存在 ⇒ 这个目录不是库（`Corrupt` 的口径一致）。
            if not path.is_file():
                raise Corrupt(
                    f"{SCHEMA_NAME} 不存在：{path}——摘要的覆盖面里它是**必有一份**的"
                    f"（列集与二级索引声明会改查询计划，两份声明不同的库不是同一个状态）")
            data = path.read_bytes()
        else:
            data = _read_prefix(path, int(want), name=name)
        total += len(data)
        # 段格式**与 06 §4.1 的探针逐字相同**（`probe3.py::bytes_digest`）：
        # `name NUL len NUL sha256(bytes)` 三段顺着喂给外层 sha256。这样两条读数
        # 只差"盖没盖 schema.json"这一个已知差异，不会因为编码换了而无法对账。
        digest.update(name.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(len(data)).encode("utf-8"))
        digest.update(b"\x00")
        digest.update(hashlib.sha256(data).digest())
    return {"state_digest": _short(digest.hexdigest()),
            "algorithm": CONTENT_DIGEST_ALGO,
            "bytes_hashed": total}


def content_digest(store) -> str:
    """内容级指纹（`sha256/bytes+schema/1`，16 位）：**已提交字节逐字节相同**才相同。

    覆盖面、每个文件读多少字节、缺文件为什么是 `Corrupt`：见模块文档。
    一次顺序读 Σlen（真库 3,088,505 字节，实测 < 10 ms；06 的口径是 < 1 s）。

    **它不证明结果相同**：同一条查询换一个编码侧，库的字节一个都没变、结果可以不同
    （E6）。「用什么算的」在 `method_digest` 那一层，两件事分开写。
    """
    return content_readout(store)["state_digest"]
