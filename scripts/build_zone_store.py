"""按「三模型齐」重建一个以 500 个**相互关联**用户为中心的库。

## 为什么不用 `demo5k`

`demo5k` 当初是「取源库前 5000 个用户 + 作者是他们的内容」。但「度数最高的
500 人」大多**不在**那 5000 人里。实测（`scripts/check_user_data.py`）：

    元数据 user     45/500     内容 answer    374/684
    内容 article   263/794     内容 pin      268/1331
    内容 comment    35/329     关注网 边      214/12452
    引用 question  341/628     合计缺 15178 处

**所以那不是一个"装了 500 人"的库，是"装了别人的库"。**

## 这个脚本装什么（用户的原话）

> 「我让你装这 500 个用户时，那这 500 个用户的所有数据，**包括元数据、关注网、
>   发表的所有内容**，都是需要入库的。这一直是我们项目的核心思想。」

四样，一样不少：

| 层 | 装什么 | 为什么 |
|---|---|---|
| 行（元数据） | 这 500 个 user 行 | 没有它，"人"这一档查不出人 |
| 行（内容） | 他们写的 **全部** answer / article / pin / comment | **不抽样**：抽了就不是"他们的数据" |
| 行（引用） | 他们 answer 指向的 question | 否则问题页一片悬空 |
| 图（关注网） | **任一端是这 500 人**的全部 follow 边 | 边要成立，**另一端也得入库**，否则是悬空边 |
| 向量 | 内容行的向量（源库有的照搬） | 第三种模型；源库没有的**如实留缺口** |

**另一端只装 `user` 行**（元数据），不装他们的内容——否则就不是"500 人的库"了。
但这样图是完整的：每条边的两端都在库里。

## 用法

```powershell
$env:PYTHONPATH='src'
py -3.11 scripts/build_zone_store.py --src _scratch/p02/mm_full --dst _scratch/zone500/mm --app-db _scratch/zone500/app.db --users 500 --force
```
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentidb import appdb  # noqa: E402
from sentidb.embedding.hashing import HashingEmbedding  # noqa: E402
from sentidb.identity import VECTORIZABLE, EntityKey  # noqa: E402
from sentidb.relational import loader  # noqa: E402

#: 带 `author_id` 的类。`question` 没有作者，靠 answer 引用带进来。
AUTHORED = ("answer", "article", "pin", "comment")

#: 一批多少条。`put_many` 让一批共享一次提交点（逐条 `put` 慢两个数量级）。
BATCH = 1000


def _op(source, key, row):
    """一条源行 → `put_many` 的一项。

    * `user` 不可向量化（`identity.VECTORIZABLE` 里没有）⇒ `RowOp`
    * 其它类里源库**没有向量**的行 ⇒ 也走 `RowOp`：**缺口如实保留**，
      那正是要测的东西（`defects.no_vector`）
    """
    from sentidb.multimodel import PutOp, RowOp

    if key.kind in VECTORIZABLE:
        vector = source.get_vector(key)
        if vector is not None:
            return PutOp(key=key, row=dict(row), vector=vector)
    return RowOp(key=key, row=dict(row))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", required=True)
    parser.add_argument("--dst", required=True)
    parser.add_argument("--app-db", required=True)
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--admin", default="admin")
    parser.add_argument("--password", default="demo1234")
    parser.add_argument("--workspace", default="关联500人")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--embedding", choices=("hash", "bge"), default="hash",
                        help="目标库的向量模型。**bge 时向量直接从源库搬**（源也是 bge 才语义正确），"
                             "不重新编码——同一模型同一文本，算两遍是浪费")
    args = parser.parse_args()

    dst = Path(args.dst)
    if dst.exists():
        if not args.force:
            print(f"目标已存在：{dst}（加 --force 覆盖）", file=sys.stderr)
            return 3
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    from sentidb.multimodel import EdgeOp, MultiModelStore

    print(f"源：{args.src}", flush=True)
    source = MultiModelStore(args.src)
    dim = int(source.vector_space_dim or 0)
    print(f"  向量维度 {dim}，head {source.head}", flush=True)

    # ── 1. 挑 500 个相互关联的人 + 他们的全部边与内容 ─────────────────
    print("1. 在关注图上挑连通块…", flush=True)
    adjacency: dict[str, set[str]] = {}
    edge_pairs: list[tuple[str, str]] = []
    segment = source._edge_segment("follow", create=False)
    if segment is not None:
        for record in segment.live_edge_records():
            try:
                left = source.key_of(record.src)
                right = source.key_of(record.dst)
            except Exception:                # noqa: BLE001 - 解不回键的跳过
                continue
            if left.kind != "user" or right.kind != "user":
                continue
            edge_pairs.append((left.src_id, right.src_id))
            adjacency.setdefault(left.src_id, set()).add(right.src_id)
            adjacency.setdefault(right.src_id, set()).add(left.src_id)
    print(f"   源库 user→user 边 {len(edge_pairs)} 条，涉及 {len(adjacency)} 人", flush=True)

    # 谁有内容（种子必须有，否则选出来的是空壳）
    authored: dict[str, list[str]] = {}
    authored_ids: dict[str, set[str]] = {kind: set() for kind in AUTHORED}
    for kind in AUTHORED:
        for _key, row in source.all_rows(kind):
            author = str(row.get("author_id") or "")
            src_id = str(row.get("src_id") or "")
            if author and src_id:
                authored.setdefault(author, []).append(kind)
                authored_ids[kind].add(src_id)
    has_content = set(authored)
    print(f"    有内容的人 {len(has_content)}", flush=True)

    candidates = [node for node in adjacency if node in has_content]
    seed = max(candidates, key=lambda n: (len(adjacency.get(n, ())), len(authored.get(n, ()))))
    chosen: list[str] = []
    seen = {seed}
    queue: deque[str] = deque([seed])
    while queue and len(chosen) < args.users:
        node = queue.popleft()
        chosen.append(node)
        neighbours = sorted(adjacency.get(node, ()),
                            key=lambda n: (n not in has_content, -len(adjacency.get(n, ()))))
        for neighbour in neighbours:
            if neighbour in seen:
                continue
            seen.add(neighbour)
            queue.append(neighbour)
    people = set(chosen)
    print(f"    选中 {len(people)} 人（种子度数 {len(adjacency.get(seed, ()))}，"
          f"有内容的 {sum(1 for n in people if n in has_content)}）", flush=True)

    # 涉及他们的边 + 另一端
    touching = [(left, right) for left, right in edge_pairs
                if left in people or right in people]
    others = set()
    for left, right in touching:
        if left not in people:
            others.add(left)
        if right not in people:
            others.add(right)
    print(f"    涉及他们的边 {len(touching)} 条，另一端 {len(others)} 人（只装元数据）", flush=True)

    # 他们要装的内容 / 被引用的 question
    wanted_content = {kind: set() for kind in AUTHORED}
    for kind in AUTHORED:
        for _key, row in source.all_rows(kind):
            if str(row.get("author_id") or "") in people:
                wanted_content[kind].add(str(row.get("src_id") or ""))
    wanted_questions: set[str] = set()
    for _key, row in source.all_rows("answer"):
        if str(row.get("author_id") or "") in people and row.get("question_id") is not None:
            wanted_questions.add(str(row["question_id"]))
    available_questions: set[str] = set()
    for _key, row in source.all_rows("question"):
        src_id = str(row.get("src_id") or "")
        if src_id in wanted_questions:
            available_questions.add(src_id)
    print("    该装：" + " · ".join(
        [f"user {len(people)}", f"另一端 user {len(others)}"]
        + [f"{kind} {len(wanted_content[kind])}" for kind in AUTHORED]
        + [f"question {len(available_questions)}"]), flush=True)

    # ── 2. 建库并写入 ────────────────────────────────────────────────
    if args.embedding == "bge":
        # 从 bge 源搬向量：**不重新编码**。前提是源库也是 bge（下面有校验）。
        from sentidb.embedding.bge import BgeEmbedding

        # **读盘上的 schema.json**，不要猜对象属性：`source.schema` 不是 dict，
        # 拿它 `.get()` 会静默得到 None，于是校验永远失败（实测就是这条）。
        import json as _json

        _schema = _json.loads((Path(args.src) / "schema.json").read_text(encoding="utf-8"))
        source_embedding = (_schema.get("embedding") or {}).get("name")
        if source_embedding != "BgeEmbedding":
            print(f"源库的 embedding 是 {source_embedding!r}，不是 BgeEmbedding——"
                  "搬过来的向量与目标库声明的模型不是同一个，语义检索会静默失真。"
                  "要么换 bge 源库，要么用 --embedding hash", file=sys.stderr)
            return 3
        target = loader.create_multimodel_store(dst, embedding=BgeEmbedding())
    else:
        target = loader.create_multimodel_store(dst, embedding=HashingEmbedding(dim=dim))
    print(f"2. 新库：{dst}", flush=True)

    def write_rows(kind: str, ids: set[str], label: str) -> int:
        written = 0
        ops = []
        for _key, row in source.all_rows(kind):
            src_id = str(row.get("src_id") or "")
            if src_id not in ids:
                continue
            key = EntityKey(kind, src_id)
            ops.append(_op(source, key, row))
            written += 1
            if len(ops) >= BATCH:
                target.put_many(ops)
                ops = []
        if ops:
            target.put_many(ops)
        print(f"    {label:22} {written:6} 条", flush=True)
        return written

    all_users = people | others
    write_rows("user", all_users, "user（500 + 另一端）")
    for kind in AUTHORED:
        write_rows(kind, wanted_content[kind], kind)
    write_rows("question", available_questions, "question（被引用）")

    # ── 3. 图：涉及他们的全部边 ─────────────────────────────────────
    print("3. 关注网…", flush=True)
    edge_ops = []
    written_edges = 0
    for left, right in touching:
        edge_ops.append(EdgeOp(relation="follow", src=left, dst=right))
        written_edges += 1
        if len(edge_ops) >= BATCH:
            target.put_many(edge_ops)
            edge_ops = []
    if edge_ops:
        target.put_many(edge_ops)
    print(f"    follow {written_edges:6} 条边（两端都已在库里）", flush=True)

    target.close()
    source.close()

    # ── 4. app.db：admin + 一个装这 500 人的区 ───────────────────────
    # **用 CLI，不猜 appdb 的内部函数**：`mm-workspace --create` /
    # `mm-ws-add --ids` 是产品的公开入口，限额、校验、审计都在里面。
    # 每条 key 都可能是一次配额扣账，所以 `mm-ws-add` 每批硬上限 1000（`cli.BULK_MAX`）。
    print("4. app.db（账号 + 区）…", flush=True)
    import io
    import tempfile
    from contextlib import redirect_stderr, redirect_stdout

    from sentidb import cli as cli_module

    def run_cli(argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = cli_module.main(list(argv)) or 0
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 2
        return code, out.getvalue(), err.getvalue()

    app_db = Path(args.app_db)
    app_db.parent.mkdir(parents=True, exist_ok=True)
    principal = appdb.bootstrap_admin(app_db, args.admin, args.password)
    print(f"    admin id={principal}", flush=True)

    base = ["--store", str(dst), "--app-db", str(app_db)]
    code, out, err = run_cli(["mm-config", "--set", "workspace.max_keys", "20000",
                              "--app-db", str(app_db), "--json"])
    print(f"    workspace.max_keys → 20000  rc={code}", flush=True)

    code, out, err = run_cli(["mm-workspace", "--create", args.workspace, *base, "--json"])
    if code != 0:
        print("建区失败：" + (out + err)[:300], flush=True)
        return 1
    payload = json.loads(out)
    ws_id = (payload.get("ws_id") or (payload.get("item") or {}).get("ws_id"))
    print(f"    区：{args.workspace} ws_id={ws_id}", flush=True)

    keys = ([("user", uid) for uid in sorted(people)]
            + [(kind, src_id) for kind in AUTHORED for src_id in sorted(wanted_content[kind])]
            + [("question", qid) for qid in sorted(available_questions)])
    batch_max = int(getattr(cli_module, "BULK_MAX", 1000))
    staging = Path(tempfile.mkdtemp())
    added = 0
    for index in range(0, len(keys), batch_max):
        chunk = keys[index:index + batch_max]
        handle = staging / f"ids-{index // batch_max + 1}.txt"
        handle.write_text("".join(f"{kind} {src_id}\n" for kind, src_id in chunk),
                          encoding="utf-8")
        code, out, err = run_cli(["mm-ws-add", "--workspace", ws_id,
                                  "--ids", str(handle), *base, "--json"])
        ok = (out or "").count('"state":"ok"') if out else 0
        added += ok
        print(f"    装成员 第 {index // batch_max + 1} 批（{len(chunk)} 条）rc={code} ok={ok}",
              flush=True)
        if code != 0:
            print("      " + (out + err)[:200], flush=True)
            break
    print(f"    成员：该装 {len(keys)} 个 key，实际加入 {added}", flush=True)

    print("=" * 60)
    print(f"完成：{dst}")
    print(f"  区 {args.workspace}  ws_id={ws_id}")
    print(f"  账号 {args.admin} / {args.password}")
    print("  下一步：用 scripts/check_user_data.py 复核三层是否齐")
    return 0


if __name__ == "__main__":
    sys.exit(main())
