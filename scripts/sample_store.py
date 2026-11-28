"""从大库里抽一小份，用于**前端/功能实测**。

## 抽样口径（用户定的）

1. **以用户为起点**：取前 N 个 `user`（默认 5000）。
2. **带上他们写的东西**：`answer` / `article` / `pin` / `comment` 里
   `author_id` 落在这些人里的，**全部带上**（不设条数上限）。
3. **问题只带被引用的那些**：上面那批 `answer.question_id` 指向的 `question`
   才进来；没被引用的不进来。**源库里就没有的也如实缺着**（那就是悬空，
   不是抽样造出来的）。
4. **关注图只留两端都在样本里的边**（与 `mm-graph --among` 的诱导边同一个语义）。

为什么不是"按 kind 各抽一批"：那样内容的作者大多不在样本里，于是几乎每条
内容都悬空、人的完整页全空 —— 那是一个看不见问题的测试库。以用户为起点，
作者与内容、图与节点都是连通的。

## 为什么用 `put_many` 而不是逐条 `put`

逐条 `put` 是**每条一次提交点**（`commit.json` 重写一次）。5000 人 + 他们
几千条内容 ≈ 上万次提交，实测 **623 秒**。`put_many` 让一批共享一次提交点
（spec §4.6.1），这是装载场景的正确入口。

用法：
    py -3.11 scripts/sample_store.py --src _scratch/p02/mm_full --dst _scratch/demo5k/mm \
                                    --app-db _scratch/demo5k/app.db --users 5000 --force
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentidb import appdb  # noqa: E402
from sentidb.embedding.hashing import HashingEmbedding  # noqa: E402
from sentidb.identity import VECTORIZABLE  # noqa: E402
from sentidb.relational import loader  # noqa: E402

#: 带作者的那些类（按 `author_id` 过滤）。`question` 不在这里：它没有作者，
#: 由"被回答引用"决定去留。
AUTHORED = ("answer", "article", "pin", "comment")

#: 一批多少条。太大吃内存，太小提交点还是多；1000 在两头都稳。
BATCH = 1000


def _op(source, key, row):
    """把一条源行变成 `put_many` 的一项。

    * `user` 不可向量化（`identity.VECTORIZABLE` 里没有它）⇒ `RowOp`。
      对它调 `get_vector` 会直接抛 `ValueError`。
    * 其它类里源库没向量的行（`defects.no_vector`）也走 `RowOp`——
      **缺口如实保留**，那正是要测的东西之一；`PutOp(vector=None)` 会被拒。
    """
    from sentidb.multimodel import PutOp, RowOp

    if key.kind in VECTORIZABLE:
        vector = source.get_vector(key)
        if vector is not None:
            return PutOp(key=key, row=dict(row), vector=vector)
    return RowOp(key=key, row=dict(row))


def _flush(target, ops, label: str) -> None:
    if not ops:
        return
    target.put_many(ops)
    print(f"      … {label} 已写 {len(ops)} 条", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", required=True)
    parser.add_argument("--dst", required=True)
    parser.add_argument("--app-db", required=True)
    parser.add_argument("--users", type=int, default=5000)
    parser.add_argument("--admin", default="admin")
    parser.add_argument("--password", default="demo1234")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    dst = Path(args.dst)
    if dst.exists():
        if not args.force:
            print(f"目标已存在：{dst}（加 --force 覆盖）", file=sys.stderr)
            return 3
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    from sentidb.multimodel import MultiModelStore

    print(f"源：{args.src}", flush=True)
    source = MultiModelStore(args.src)
    dim = int(source.vector_space_dim or 0)
    print(f"  向量维度 {dim}，head {source.head}", flush=True)

    target = loader.create_multimodel_store(dst, embedding=HashingEmbedding(dim=dim))
    print(f"新库：{dst}", flush=True)

    # ── 1. 用户（起点）────────────────────────────────────────────────
    people: set[str] = set()
    ops = []
    for key, row in source.all_rows("user"):
        if len(people) >= args.users:
            break
        people.add(str(row.get("src_id")))
        ops.append(_op(source, key, row))
        if len(ops) >= BATCH:
            _flush(target, ops, "user")
            ops = []
    _flush(target, ops, "user")
    print(f"  1. user       {len(people):6} 个（起点）", flush=True)

    # ── 2. 他们写的东西 + 记下被引用的 question_id ────────────────────
    wanted_questions: set[str] = set()
    for kind in AUTHORED:
        if int(source.live_rows(kind)) == 0:
            print(f"  2. {kind:10}      0（源库这一类是空的）", flush=True)
            continue
        kept = 0
        ops = []
        for key, row in source.all_rows(kind):
            if str(row.get("author_id")) not in people:
                continue
            ops.append(_op(source, key, row))
            kept += 1
            if kind == "answer" and row.get("question_id") is not None:
                wanted_questions.add(str(row["question_id"]))
            if len(ops) >= BATCH:
                _flush(target, ops, kind)
                ops = []
        _flush(target, ops, kind)
        print(f"  2. {kind:10} {kept:6} 条（作者在样本里的，全部带上）", flush=True)

    # ── 3. 问题：只带被回答引用的那些 ─────────────────────────────────
    kept_questions = 0
    if wanted_questions:
        ops = []
        for key, row in source.all_rows("question"):
            if str(row.get("src_id")) not in wanted_questions:
                continue
            ops.append(_op(source, key, row))
            kept_questions += 1
            if len(ops) >= BATCH:
                _flush(target, ops, "question")
                ops = []
        _flush(target, ops, "question")
    missing = len(wanted_questions) - kept_questions
    print(f"  3. question   {kept_questions:6} 条（被引用的 {len(wanted_questions)} 个里"
          + (f"；{missing} 个源库里就没有 ⇒ 悬空，如实保留" if missing else "")
          + "）", flush=True)

    # ── 4. 关注图：只留两端都在样本里的边 ─────────────────────────────
    from sentidb.multimodel import EdgeOp

    edge_ops = []
    edges = 0
    for token in sorted(people):
        for neighbour in source.out_neighbors(token):
            if getattr(neighbour, "src_id", None) in people:
                edge_ops.append(EdgeOp(relation="follow", src=token,
                                       dst=neighbour.src_id))
                edges += 1
                if len(edge_ops) >= BATCH:
                    target.put_many(edge_ops)
                    edge_ops = []
    if edge_ops:
        target.put_many(edge_ops)
    print(f"  4. follow     {edges:6} 条边（两端都在样本的 {len(people)} 人里）", flush=True)

    target.close()
    source.close()

    # ── app.db ────────────────────────────────────────────────────────
    app_db = Path(args.app_db)
    if app_db.exists():
        app_db.unlink()
    app_db.parent.mkdir(parents=True, exist_ok=True)
    admin = appdb.bootstrap_admin(app_db, args.admin, args.password)
    appdb.write_session(app_db, admin, store=dst)
    print(f"\nadmin 已建：{args.admin} / {args.password}")
    print(f"  app.db：{app_db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
