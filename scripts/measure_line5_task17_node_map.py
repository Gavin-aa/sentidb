#!/usr/bin/env python
"""量 `_node_map()` 与 `_committed_vector_records()` 各读了几次盘 —— Task 17 的**基线读数**。

spec §4.6.2 的诊断是"`put_edge` 是 `O(边数 × 节点数)`、`put` 每个实体整表重读一次向量清单"。
计划 Task 17 Step 1 要求把"现在有多慢"变成一条**不靠计时**的判据——因为计时在 CI 上不稳，
而且"快了一点"对一个仍然是 `O(E×N)` 的实现也可能成立。这个脚本产出的就是那条判据的两列数。

    python scripts/measure_line5_task17_node_map.py            # 默认 25/50/100/200
    python scripts/measure_line5_task17_node_map.py 100 200 400

## 口径（缺一条这个读数就会被读错）

1. **`reads` 只在"真的要读盘"那一支上计数**（`_node_map` 看 `self._nodes is None`、
   `_committed_vector_records` 看 `self._vector_ids is None`）。命中缓存的调用**不花代价**，
   算进去会让读数虚高。
   ⚠️ **不许挂 `_committed_vector_ids`**：T-d 之后 `_append_vector` 的行号计算改读
   `_committed_vector_records()`（唯一解析者，ids 由它派生）⇒ 挂 ids 会让**写路径**的
   读盘次数**隐身**，磁盘上真的每项重读一遍、读数却只剩 `vector_live_rows()` 那一次
   （同一个计数器在 `tests/test_batch_commit.py` 的 `_ReadCounter` 里也这么挂）。
2. **`lines` 数的是"每次读时文件行数"之和**，不是"最后一次文件的行数"——
   前者才是平方项（它把"读了 2N 次、每次的表都比上一次长"累加起来）。
3. **端点每次都用新的**：反复用同一对端点会在缓存里命中，那条边根本不触发重读，
   读数会假性变小——而真库 4115 条边涉及 3690 个用户，端点一直在变新。

**这个脚本不碰源码**：两个方法都是**在进程里包一层**数的，跑完在 `finally` 里还原。

## 基线（2026-10-01 实测，本机；2026-10-02 Task 17 实施前**独立复跑、逐项相同**）

```
   边数 N |   节点表读盘次数 |   节点表解析行数 |   向量清单读盘次数
      25 |             50 |           1,225 |              0
      50 |            100 |           4,950 |              0
     100 |            200 |          19,900 |              0
     200 |            400 |          79,800 |              0
```

* **`读盘次数 = 2N`，一条不差**（两个端点各一次整表重读）；
* **`解析总行数 ≈ 2N²`**：N 每翻一倍这一列涨 **4.01 倍**（4.04 / 4.02 / 4.01）；
* 改之后该是 **`读盘次数 ≤ 一个小常数`、`解析总行数 ≈ 2N`**——**一个"加个 LRU"的实现
  改不动这两列的斜率**，这正是判据 1 要的"行为句"。
* `--entities` 那一列单量 `put`：**N 个实体 ⇒ N 次向量清单读盘**（`_append_vector` 在追加之前
  要读 `vector_live_rows()`，见 spec §4.6.2 的"实测一"）。

## ⚠️ 两张表的**口径不同**，这一点必须写在读数旁边（Task 17 实施时补）

上面那张表是**逐条提交**（每条边各自一次 `commit.json`）——**改之前只有这一种写法**
（那时还没有批接口）。所以"改之后"要在**同一个脚本的第二张表**里量：同一份工作
**装在一个批里**（`put_many`），批跑完**再读一次**（`node_count()` / `vector_rows`）。

两张表不是"同一段代码的前后"，而是**同一份工作的两种提交粒度**：
真库那条装载路径改的正是粒度（11525 笔提交 → 2 笔），而"其间不提交"这句话
只有批接口能表达。

## 改之后（2026-10-02 实测，本机，与上面那张表**同一份夹具形状**）

```
【表一】逐条提交（每条边各一次提交）——**斜率没变，只是常数减半**
   边数 N | 节点表 reads | 节点表 lines | 向量清单 reads
      25 |           25 |          600 |             0
      50 |           50 |        2,450 |             0
     100 |          100 |        9,900 |             0
     200 |          200 |       39,800 |             0
 只有实体 20/50 ⇒ 向量清单 reads 20/50（节点表 0）

【表二】整批一次提交（批里实体与边混装）
   边数 N | 节点表 reads | 节点表 lines | 向量清单 reads
      25 |            2 |           50 |             1
      50 |            2 |          100 |             1
     100 |            2 |          200 |             1
     200 |            2 |          400 |             1
 只有实体 20/50 ⇒ 节点表 reads 1/1、向量清单 reads 2/2、**向量清单 lines 20/50**
```

* **表二**才是判据 1 要的"行为句"：`reads` 是**与 N 无关的小常数**（节点表 2 =
  批里第一次读 + 提交之后读一次；向量清单 2 = 第一条向量之前读一次 + 提交之后读一次），
  `lines` 与 N **成线性**（节点表恰好 2N、向量清单恰好 N）。**一个"加个 LRU"或
  "把常数改小"的实现改不动这两列的斜率**；
* **表一**改之后仍在：`reads` 2N→N、`lines` ≈2N²→≈N²/2——**只是常数减半**。
  这不是"没改好"，是**判据本身要求"其间不提交"**：每条边各自一次提交，就必然
  每条边重读一次已提交状态。**批才是那条判据的现场**（也是真库那条路）。
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sentidb.identity import EntityKey                          # noqa: E402
from sentidb.multimodel import (NODE_FILE, VECTOR_IDS, EdgeOp, MultiModelStore,   # noqa: E402
                                PutOp)

_ORIG_NODE_MAP = MultiModelStore._node_map
_ORIG_VECTOR_RECORDS = MultiModelStore._committed_vector_records

_COUNTS: dict[str, int] = {}


def _counting_node_map(self):
    if self._nodes is None:
        _COUNTS["node_reads"] += 1
        path = self.path / NODE_FILE
        if path.is_file():
            _COUNTS["node_lines"] += sum(1 for _ in path.open(encoding="utf-8"))
    return _ORIG_NODE_MAP(self)


def _counting_vector_records(self):
    _COUNTS["vec_calls"] += 1
    if self._vector_ids is None:
        _COUNTS["vec_reads"] += 1
        path = self.path / VECTOR_IDS
        if path.is_file():
            _COUNTS["vec_lines"] += sum(1 for _ in path.open(encoding="utf-8"))
    return _ORIG_VECTOR_RECORDS(self)


def _blank() -> dict:
    return {"node_reads": 0, "node_lines": 0, "vec_calls": 0, "vec_reads": 0,
            "vec_lines": 0}


def measure(n_edges: int, n_entities: int = 0) -> dict:
    _COUNTS.clear()
    _COUNTS.update(_blank())
    MultiModelStore._node_map = _counting_node_map
    MultiModelStore._committed_vector_records = _counting_vector_records
    try:
        with tempfile.TemporaryDirectory(prefix="mm_task17_") as tmp:
            store = MultiModelStore(Path(tmp) / "mm")
            store.create()
            started = time.perf_counter()
            for i in range(n_entities):
                store.put(EntityKey("answer", i),
                          row={"body_text": f"正文 {i}", "voteup_count": i},
                          vector=[float(i), 1.0])
            for i in range(n_edges):
                store.put_edge("follow", EntityKey("user", f"{i:032x}"),
                               EntityKey("user", f"{i + 10 ** 6:032x}"))
            elapsed = time.perf_counter() - started
            store.close()
    finally:
        MultiModelStore._node_map = _ORIG_NODE_MAP
        MultiModelStore._committed_vector_records = _ORIG_VECTOR_RECORDS
    out = dict(_COUNTS)
    out.update({"n_edges": n_edges, "n_entities": n_entities, "secs": elapsed})
    return out


def measure_batch(n_edges: int, n_entities: int = 0) -> dict:
    """同一份工作，但**装在一个批里**（`put_many`）——"其间不提交"那条判据的现场。

    与 `measure()` 的三点差别（口径必须一起读）：

    1. **提交粒度**：`measure()` 逐条提交（每条边各换一次 `commit.json`），
       这里**整批一次**——改之前没有批接口，所以基线只能逐条量；
    2. **批里两种操作混装**：实体走 `PutOp`、边走 `EdgeOp`（spec §4.6.1 的 ⚠️：
       批必须能同时装两边，否则"半批"的实现照样全绿）；
    3. **批跑完再读一次**（`node_count()` / `vector_rows`）：那一次读解析的就是
       **整张表**（2E 行 / N 行），也就是"lines ≈ 2N"那个读数的来源。
       不读那一次的话，lines 是 0——而 0 会被误读成"测量装置坏了"。
    """
    _COUNTS.clear()
    _COUNTS.update(_blank())
    MultiModelStore._node_map = _counting_node_map
    MultiModelStore._committed_vector_records = _counting_vector_records
    try:
        with tempfile.TemporaryDirectory(prefix="mm_task17_batch_") as tmp:
            store = MultiModelStore(Path(tmp) / "mm")
            store.create()
            started = time.perf_counter()
            ops: list = [
                PutOp(EntityKey("answer", i),
                      row={"body_text": f"正文 {i}", "voteup_count": i},
                      vector=[float(i), 1.0])
                for i in range(n_entities)]
            ops += [
                EdgeOp("follow", EntityKey("user", f"{i:032x}"),
                       EntityKey("user", f"{i + 10 ** 6:032x}"))
                for i in range(n_edges)]
            store.put_many(ops)
            store.node_count()                  # 提交之后的那一次"整表读"
            store.vector_rows
            elapsed = time.perf_counter() - started
            store.close()
    finally:
        MultiModelStore._node_map = _ORIG_NODE_MAP
        MultiModelStore._committed_vector_records = _ORIG_VECTOR_RECORDS
    out = dict(_COUNTS)
    out.update({"n_edges": n_edges, "n_entities": n_entities, "secs": elapsed})
    return out


def main(argv: list[str]) -> int:
    sizes = [int(x) for x in argv[1:]] or [25, 50, 100, 200]
    print("口径：reads = 真的读盘并解析整张表的次数（命中缓存不算）；"
          "lines = 那些读各自解析的行数之和")
    print()
    print("【表一】逐条提交（每条边各换一次 commit.json）——**改之前的基线就是这个形状**")
    print(f"{'边数 N':>7} {'实体':>5} | {'节点表 reads':>13} {'节点表 lines':>13} | "
          f"{'向量清单 reads':>14} | {'耗时 s':>8}")
    print("-" * 78)
    for n in sizes:
        r = measure(n)
        print(f"{r['n_edges']:>7} {r['n_entities']:>5} | {r['node_reads']:>13} "
              f"{r['node_lines']:>13} | {r['vec_reads']:>14} | {r['secs']:>8.2f}")
    print()
    print("再看一组「只有实体」的（量 `put` 那条路）：")
    for n in (20, 50):
        r = measure(0, n)
        print(f"{r['n_edges']:>7} {r['n_entities']:>5} | {r['node_reads']:>13} "
              f"{r['node_lines']:>13} | {r['vec_reads']:>14} | {r['secs']:>8.2f}")
    print()
    print("【表二】整批一次提交（`put_many`，批里实体与边混装）——**「其间不提交」的现场**")
    print(f"{'边数 N':>7} {'实体':>5} | {'节点表 reads':>13} {'节点表 lines':>13} | "
          f"{'向量清单 reads':>14} | {'耗时 s':>8}")
    print("-" * 78)
    for n in sizes:
        r = measure_batch(n)
        print(f"{r['n_edges']:>7} {r['n_entities']:>5} | {r['node_reads']:>13} "
              f"{r['node_lines']:>13} | {r['vec_reads']:>14} | {r['secs']:>8.2f}")
    print()
    print("再看一组「只有实体」的（**向量清单那一列也印出来**——它是「塌下来」的另一半）：")
    print(f"{'实体 N':>7} | {'节点表 reads':>13} | {'向量清单 reads':>14} "
          f"{'向量清单 lines':>15}")
    print("-" * 58)
    for n in (20, 50):
        r = measure_batch(0, n)
        print(f"{r['n_entities']:>7} | {r['node_reads']:>13} | {r['vec_reads']:>14} "
              f"{r['vec_lines']:>15}")
    print()
    print("读法：表二里 reads 是**小常数**（与 N 无关）、lines ≈ 2N（节点表）/ ≈N（向量清单）；")
    print("表一里 reads 仍是 N（每条一次提交，一次整表读）、lines ≈ N²/2——**斜率没变**。")
    print("所以判据 1 的那句话（「其间不提交 ⇒ reads 不随 E 增长」）**只有批能表达**；")
    print("而**同一身份一批内写两次仍只有一行活行**（I-MODEL，见 spec §4.6.2 的判据 2），")
    print("那一条在 `tests/test_batch_commit.py` 里钉着。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
