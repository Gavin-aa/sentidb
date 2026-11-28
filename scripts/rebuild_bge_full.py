"""把 `p02/mm_full`（hash 向量）整库重建成 **bge 语义向量**的库。

## 为什么不用 `mm-import --from-raw`

`mm-import --from-raw data/crawl/raw` 实测 **85 KB/s**：那个目录是 71,812 个
10KB 小文件，而 `load_all_multimodel()` 分**六趟**扫同一目录
（`_mm_users` / `_mm_questions_and_answers` / `_mm_articles` / `_mm_pins` /
`_mm_comments` / `_follow_edges`），每趟重新列一遍。按那个速率 752 MB 要 2.5 小时。

`p02/mm_full` 已经是**转形后**的语料（列、文本、边都在），从它搬是顺序读段，
快一个数量级，而且语义等价——它本来就是 raw 转出来的那一份。

## 装什么

| 层 | 来源 | 处理 |
|---|---|---|
| 行（用户） | `user` 全部活行 | `RowOp`（`user` 不可向量化） |
| 行（内容） | question/answer/article/pin/comment 全部活行 | 有文本 ⇒ `PutOp(vector=bge.embed)`；没文本 ⇒ `RowOp`（**缺口如实保留**） |
| 图 | `follow` 全部边 | `EdgeOp` |
| 向量模型 | — | `BgeEmbedding()`（`BAAI/bge-small-zh-v1.5`，512 维） |

## 用法

```powershell
$env:PYTHONPATH='src'
$env:HF_HUB_OFFLINE='1'; $env:TRANSFORMERS_OFFLINE='1'   # 否则会去 HF 校验版本，卡在网络重试
py -3.11 -u scripts/rebuild_bge_full.py --src _scratch/p02/mm_full --dst _scratch/bge_full/mm --force
```
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentidb.embedding.bge import BgeEmbedding  # noqa: E402
from sentidb.identity import VECTORIZABLE, EntityKey  # noqa: E402
from sentidb.relational import loader  # noqa: E402

#: 内容类（按这个顺序装：先短文本，编码快的先落盘，进度更早可见）
CONTENT_KINDS = ("question", "comment", "article", "pin", "answer")

#: 每批编码多少条。32 在 CPU 上实测最稳（8 更慢、64 收益不明显且吃内存）。
ENCODE_BATCH = 32

#: 每批 `put_many` 多少条。
WRITE_BATCH = 1000


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", required=True)
    parser.add_argument("--dst", required=True)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--limit-per-kind", type=int, default=0,
                        help="调试用：每类只搬 N 条（0 = 全量）")
    args = parser.parse_args()

    dst = Path(args.dst)
    if dst.exists() and any(dst.iterdir()):
        if not args.force:
            print(f"目标非空：{dst}（加 --force 清空）", file=sys.stderr)
            return 3
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)

    from sentidb.multimodel import EdgeOp, MultiModelStore, PutOp, RowOp

    started = time.time()
    print(f"源：{args.src}", flush=True)
    source = MultiModelStore(args.src)
    vector_text = dict(source.vector_text)
    print(f"  vector_text = {vector_text}", flush=True)

    print("加载 bge 模型（离线）…", flush=True)
    t0 = time.time()
    model = BgeEmbedding()
    print(f"  就绪 {time.time() - t0:.1f}s  dim={model.dim}", flush=True)

    target = loader.create_multimodel_store(dst, embedding=model)
    print(f"新库：{dst}（embedding 已写进 schema.json）", flush=True)

    # ── 1. 用户（不可向量化，纯行）──────────────────────────────────
    users = list(source.all_rows("user"))
    if args.limit_per_kind:
        users = users[: args.limit_per_kind]
    ops: list = []
    written_users = 0
    for key, row in users:
        ops.append(RowOp(key=EntityKey("user", str(row.get("src_id"))), row=dict(row)))
        written_users += 1
        if len(ops) >= WRITE_BATCH:
            target.put_many(ops)
            ops = []
    if ops:
        target.put_many(ops)
    print(f"  user      {written_users:7} 行（无向量）  {time.time() - started:6.0f}s", flush=True)

    # ── 2. 内容（有文本的编 bge，没文本的如实留缺口）─────────────────
    totals: dict[str, int] = {}
    encoded = 0
    textless = 0
    for kind in CONTENT_KINDS:
        live = int(source.live_rows(kind))
        if live == 0:
            print(f"  {kind:9} 0 条", flush=True)
            continue
        column = vector_text.get(kind) or "body_text"
        rows = list(source.all_rows(kind))
        if args.limit_per_kind:
            rows = rows[: args.limit_per_kind]
        kind_ops: list = []
        kind_count = 0
        buffer_rows: list[dict] = []
        buffer_keys: list[EntityKey] = []
        buffer_texts: list[str] = []

        def flush_buffer() -> None:
            """把攒够的一批编码后写盘。**这是唯一调用 bge 的地方**。"""
            nonlocal encoded
            if not buffer_texts:
                return
            # `model.embed()` 返回 **numpy 二维数组**，而 `PutOp` 的 `vector` 只要
            # list/tuple（"一个向量是若干分量"）。不转就当场 ValueError——实测报错
            # 原文："question 的向量必须是 list/tuple…收到 ndarray"。
            vectors = model.embed(buffer_texts).tolist()
            for key, row, vector in zip(buffer_keys, buffer_rows, vectors):
                kind_ops.append(PutOp(key=key, row=dict(row), vector=vector))
            encoded += len(buffer_texts)
            buffer_texts.clear()
            buffer_keys.clear()
            buffer_rows.clear()
            while len(kind_ops) >= WRITE_BATCH:
                target.put_many(kind_ops[:WRITE_BATCH])
                del kind_ops[:WRITE_BATCH]

        for _key, row in rows:
            src_id = str(row.get("src_id"))
            form = EntityKey(kind, src_id)
            text = str(row.get(column) or "")
            kind_count += 1
            if not text:
                # 裁定①：**这条实体本来就不欠向量** ⇒ 走 RowOp，不写空向量
                kind_ops.append(RowOp(key=form, row=dict(row)))
                textless += 1
                if len(kind_ops) >= WRITE_BATCH:
                    target.put_many(kind_ops)
                    kind_ops = []
                continue
            buffer_rows.append(row)
            buffer_keys.append(form)
            buffer_texts.append(text)
            if len(buffer_texts) >= ENCODE_BATCH:
                flush_buffer()
        flush_buffer()
        if kind_ops:
            target.put_many(kind_ops)
        totals[kind] = kind_count
        print(f"  {kind:9} {kind_count:7} 条（已编码 {encoded}）  {time.time() - started:6.0f}s",
              flush=True)

    # ── 3. 关注图 ──────────────────────────────────────────────────
    segment = source._edge_segment("follow", create=False)
    edges = 0
    edge_ops: list = []
    if segment is not None:
        for record in segment.live_edge_records():
            try:
                left = source.key_of(record.src)
                right = source.key_of(record.dst)
            except Exception:                # noqa: BLE001 - 解不回键的边跳过
                continue
            if left.kind != "user" or right.kind != "user":
                continue
            edge_ops.append(EdgeOp(relation="follow", src=left.src_id, dst=right.src_id))
            edges += 1
            if len(edge_ops) >= WRITE_BATCH:
                target.put_many(edge_ops)
                edge_ops = []
    if edge_ops:
        target.put_many(edge_ops)
    print(f"  follow    {edges:7} 条边  {time.time() - started:6.0f}s", flush=True)

    source.close()
    target.close()
    print()
    print("=" * 58)
    print(f"完成 {dst}")
    print(f"  用户 {written_users}  内容 {sum(totals.values())}  边 {edges}")
    print(f"  已编码 {encoded} 条，无文本（留缺口）{textless} 条")
    print(f"  耗时 {(time.time() - started) / 60:.1f} 分钟")
    return 0


if __name__ == "__main__":
    sys.exit(main())
