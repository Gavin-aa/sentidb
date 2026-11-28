#!/usr/bin/env python
"""建一个**秒级**的小多模型库，给 README 的三条 `mm-hybrid` 命令实跑用。

    python scripts/make_mm_demo.py data/mm_demo        # 建库（毫秒级）
    python scripts/make_mm_demo.py data/mm_demo --force  # 重建（只删一个看得到的多模型库）

## 为什么单独有这么一个脚本，而不复用 `scripts/migrate_line5_task14.py`

那一条走的是**真数据**（`data/crawl/raw/` 下 2000+ 个抓取文件），实测 **431.6 秒**。
README 里的命令必须是**便宜、可复现**的，所以这里手写一份小 `raw/`（三张行段表 +
六条回答 + 两条边），建完几百毫秒。而**建法一个字不差**：同一个
`loader.load_all_multimodel`、同一套提取规则（`pick_body` / `html_to_text` /
`pin_to_text`）、向量同样由嵌入模型现算——"小库能跑"与"真库能跑"因此不是两回事，
差别只在规模。

**Task 20（spec §5.3.2）：两个库在建完时都封存图侧**（`seal=True`），于是这个小库
盘上也有 `follow.out` / `follow.in` 两份派生邻接——**与真库同形**。
封存一个字都不改变下面那些命令的输出（读路径从扫边段换成 CSR，答案一样），
这一点是**封与不封各跑一遍逐字比对过**的（见计划 Task 20 Step 2 与它的 G 条目）。

## 两件必须对齐的事（不对齐，README 的三条命令就跑不起来）

1. **维度。** CLI 的 `--embedding hash` 建的是 `HashingEmbedding(dim=cli.HASH_DIM)`
   （512 维）。这个 demo 库**必须用同一个维度**建，否则 CLI 一打开就报"查询向量有
   512 维，而这个库的向量空间是 128 维"——那个红与"门面接没接上"毫无关系。
   常量从**定义处** import（`cli.HASH_DIM`），不在这里另写一个 512。
2. **建库时就声明模型**（Task 15 Step 1）。`create_multimodel_store(..., embedding=…)`
   把"这个库是谁建的"写进 `schema.json`；不声明的话盘上没有 `embedding` 这一段，
   开库那道"同维度、不同模型"的校验在这个库上**永远不会触发**（G121 现象一）。
   声明之后，README 里那条 `--embedding bge` 才验得出"它真的会拒"。

## 夹具的口径与来源

小 `raw/` 的结构照 `tests/test_oracle.py::_migration_raw`（那是两条写入路径共用的
那份夹具）写，**同一种文件命名**（`*__{后缀}.json`，见 `loader._glob`）：多一条
`<owner>__followees_p0.json` 落下两条关注边，好让"图 → 关系 → 向量"三段都有东西可走。
（这些名字是**运行期写出来的夹具文件**，不是仓库文件——上面写成占位符，免得
`scripts/check_doc_references.py` 把它们当成"承诺过但没建"的文件。）
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sentidb import cli
from sentidb.cli import HASH_DIM                                 # noqa: E402
from sentidb.embedding.hashing import HashingEmbedding           # noqa: E402
from sentidb.relational import loader                            # noqa: E402


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def write_demo_raw(raw: Path) -> None:
    """写一份小 `raw/`：**覆盖七张表**，且每种"边界"都留了一条现场。

    边界是刻意的，README 的读数要靠它们才有意义：

    * 回答 104（赞同 10）：作者被关注，但**赞同数不达标** ⇒ 被 `--min-voteup 100` 挡住；
    * 回答 105（赞同 900）：赞同数最高，但作者 u4 **没被关注** ⇒ 被图那一段挡住；
      这两条一起才说明"筛选真的发生了"，而不是"库里恰好只有三条"。
    * `<owner>__answers_p0.json` 是回答 101 的**列表版（更长）**：`pick_body` 那条规则
      （取更完整的一版）因此真的被走到。列表版的正文里带着一段 HTML 缩进，
      用来现场演示"空白归一化"（规则 3）。
    """
    raw.mkdir(parents=True, exist_ok=True)

    # 用户：u1 是我（有资料页 ⇒ depth=full），u2/u3 是被关注的人，u4 只在回答里出现
    # （没有关注关系 ⇒ 载入器按 G2 补一个占位行，depth=list）。
    _write_json(raw / "u1__profile_p0.json",
                {"id": "u1", "url_token": "u1", "name": "我",
                 "follower_count": 3, "answer_count": 0})
    _write_json(raw / "u1__followees_p0.json",
                {"data": [{"id": "u2", "url_token": "u2", "name": "甲",
                           "headline": "写地震科普的那个人"},
                          {"id": "u3", "url_token": "u3", "name": "乙"}]})

    # 回答：详情版。`content` 是 HTML（`html_to_text` 按块级标签转换行）。
    _write_json(raw / "a101__answer_detail_p0.json",
                {"id": 101, "content": "<p>地震发生时先就近躲到结实的桌子下，护住头颈，"
                                       "等主震过去再撤离。</p>",
                 "created_time": 100, "updated_time": 200, "voteup_count": 300,
                 "comment_count": 5,
                 "reaction": {"statistics": {"like_count": 12, "favorites": 7}},
                 "question": {"id": 1, "title": "地震来了怎么办", "created": 1,
                              "updated_time": 2},
                 "author": {"id": "u2", "name": "甲"}})
    _write_json(raw / "a102__answer_detail_p0.json",
                {"id": 102, "content": "<p>地震之后第一件事是检查燃气与电路，"
                                       "别急着开灯。</p>",
                 "created_time": 110, "updated_time": 210, "voteup_count": 150,
                 "comment_count": 2, "question": {"id": 1, "title": "地震来了怎么办"},
                 "author": {"id": "u2", "name": "甲"}})
    _write_json(raw / "a103__answer_detail_p0.json",
                {"id": 103, "content": "<p>这句话说的是地震预警系统：它抢在那几秒之前"
                                       "把警报发出去。</p>",
                 "created_time": 120, "updated_time": 220, "voteup_count": 120,
                 "comment_count": 1, "question": {"id": 2, "title": "地震预警有用吗"},
                 "author": {"id": "u3", "name": "乙"}})
    # 赞同数不达标（10 < 100）：作者被关注，仍然进不了候选集。
    _write_json(raw / "a104__answer_detail_p0.json",
                {"id": 104, "content": "<p>地震云的传闻没有观测依据。</p>",
                 "created_time": 130, "updated_time": 230, "voteup_count": 10,
                 "comment_count": 0, "question": {"id": 2, "title": "地震预警有用吗"},
                 "author": {"id": "u3", "name": "乙"}})
    # 赞同数最高（900），但作者 u4 **不在关注集合里**：被图那一段挡住。
    _write_json(raw / "a105__answer_detail_p0.json",
                {"id": 105, "content": "<p>地震预警系统的原理，以及这几秒能做什么。</p>",
                 "created_time": 140, "updated_time": 240, "voteup_count": 900,
                 "comment_count": 30, "question": {"id": 2, "title": "地震预警有用吗"},
                 "author": {"id": "u4", "name": "丙"}})

    # 回答 101 的**列表版**：更长（带缩进空白）⇒ 规则 1 与规则 3 的现场。
    _write_json(raw / "u2__answers_p0.json",
                {"data": [{"id": 101,
                           "content": "<p>地震发生时先就近躲到结实的桌子下，护住头颈，"
                                      "等主震过去再撤离。\n    详见 "
                                      "https://example.invalid/earthquake</p>"}]})

    # 文章（正文列是 `excerpt`：设计文档 §1 说它没有正文）与想法（结构化块）。
    _write_json(raw / "u2__articles_p0.json",
                {"data": [{"id": 201, "title": "家庭防震清单", "excerpt": "手电、饮水、"
                           "口哨，还有一份写着血型的卡片。", "author": {"id": "u2"},
                           "created": 150, "updated": 250, "comment_count": 3,
                           "reaction": {"statistics": {"like_count": 9}}}]})
    _write_json(raw / "u3__pins_p0.json",
                {"data": [{"id": 301, "author": {"id": "u3"}, "created": 160,
                           "updated": 260, "like_count": 4, "comment_count": 1,
                           "content": [{"own_text": "地震预警那几秒"},
                                       {"content": "关火、开门、远离玻璃"}]}]})


def prepare(target: Path, force: bool) -> None:
    """目标目录要么不存在、要么是空的；`--force` 时只删一个**看得到的多模型库**。"""
    if target.exists() and not target.is_dir():
        raise SystemExit(f"{target} 是一个文件，不是目录——它不该是这里")
    if target.is_dir() and any(target.iterdir()):
        if not force:
            raise SystemExit(
                f"{target} 里已经有东西（{len(list(target.iterdir()))} 项）。这个脚本只建"
                f"**新库**、不覆盖：要重建请自己删掉它，或加 --force（它只删多模型库）")
        if not (target / "schema.json").is_file():
            raise SystemExit(
                f"--force 只删**多模型库**（认 schema.json 这个文件），而 {target} 里没有它"
                f"——不敢删一个来历不明的目录")
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)


def _bootstrap(target: Path, app_db: Path, name: str, password: str) -> None:
    """引导第一个管理员并立刻登录（`mm-account --init` + `mm-login`）。

    ## 为什么这一步必须由本脚本代做

    19 条 `mm-*` **一律要求登录**（`_require_mm_login`），所以在"建库"和"跑第一条命令"
    之间横着三道门：`app.db` 不存在 ⇒ `mm-account --init` ⇒ `mm-login`。缺任何一步，
    本脚本原来打印的那条"接下来"命令都会以 **rc=3** 结束。

    那三道门本身是**对的**（身份进机制），错的是**没人把"建库"与"能跑"接起来**：
    README 全篇 0 次提到 `mm-account` / `mm-login`，而本脚本打印的下一条命令不带
    `--app-db`。这里用 `cli.main(argv)` 走**同一条** CLI 路径（不复制任何门与文案），
    于是"脚本引导出来的状态"与"人手工敲出来的状态"不可能不一致。
    """
    previous = os.environ.get("SENTIDB_PASSWORD")
    os.environ["SENTIDB_PASSWORD"] = password
    try:
        for argv in (["mm-account", "--app-db", str(app_db), "--init", name],
                     ["mm-login", name, "--store", str(target), "--app-db", str(app_db)]):
            code = cli.main(argv)
            if code != 0:
                raise SystemExit(f"引导失败（{argv[0]} 退 {code}）：库建好了，但登录没成")
    finally:
        if previous is None:
            os.environ.pop("SENTIDB_PASSWORD", None)
        else:
            os.environ["SENTIDB_PASSWORD"] = previous


def main() -> int:
    parser = argparse.ArgumentParser(description="建一个秒级的小多模型库")
    parser.add_argument("target", nargs="?", default="data/mm_demo",
                        help="库目录（默认 data/mm_demo）")
    parser.add_argument("--force", action="store_true",
                        help="目录里已有东西时：只删一个含 schema.json 的多模型库再重建")
    parser.add_argument("--bootstrap", nargs="?", const="admin", default=None, metavar="NAME",
                        help="建库后顺手引导一个管理员并登录（默认 admin）。口令取 "
                             "--password，其次 SENTIDB_PASSWORD，都没有就用演示口令 demo1234")
    parser.add_argument("--password", default=None,
                        help="引导管理员用的口令（不给则取 SENTIDB_PASSWORD，再不给用演示口令）")
    parser.add_argument("--app-db", default=None,
                        help="app.db 路径（默认 <库目录的父目录>/app.db）")
    args = parser.parse_args()

    target = Path(args.target)
    prepare(target, args.force)

    # `raw/` 写在库目录**旁边**（`<target>.raw/`）而不是库里面：多模型库目录里出现
    # 一堆 `*__*_p0.json` 会让"这是一个库"这件事变得难认，而载入器只认后缀、不认位置。
    raw = target.with_name(target.name + ".raw")
    if raw.is_dir():
        shutil.rmtree(raw)
    write_demo_raw(raw)

    # **建库时就声明模型**（见模块 docstring 第 2 条）。载入器随后用的就是 store 自己
    # 声明的这一个（`load_all_multimodel` 的 docstring 写了那个顺序），所以盘上记的名字
    # 与实际算进库里的向量只能是同一个模型。
    model = HashingEmbedding(dim=HASH_DIM)
    store = loader.create_multimodel_store(target, embedding=model)
    try:
        counts = loader.load_all_multimodel(store, raw, seal=True)
        recorded = store.embedding_recorded
    finally:
        store.close()

    app_db = Path(args.app_db) if args.app_db else target.parent / "app.db"
    password = args.password or os.environ.get("SENTIDB_PASSWORD") or "demo1234"
    if args.bootstrap:
        _bootstrap(target, app_db, args.bootstrap, password)

    print(f"小多模型库建好了：{target}")
    print(f"  向量模型（写进 schema.json 的那一个）：{recorded}，维度 {model.dim}")
    print("  七张表的行数：" + "，".join(
        f"{name}={counts[name]}" for name in
        ("users", "questions", "answers", "articles", "pins", "follows", "contents")))
    print("  关注边：u1 → u2 / u1 → u3（回答 101–103 的作者）")

    if args.bootstrap:
        print(f"  管理员：{args.bootstrap}（app.db：{app_db}）")
        print(f"  演示口令：{password}  ← 只是本地演示，别拿它护真数据")
        print("接下来（下面这条命令，建完库就能直接跑）：")
        print(f"  python -m sentidb.cli mm-hybrid --store {target.as_posix()}"
              f" --app-db {app_db.as_posix()} --follower u1"
              f" --min-voteup 100 --query \"这句话\" -k 3 --explain")
    else:
        print("接下来要先过身份那三道门（19 条 mm-* 一律要求登录）：")
        print(f"  python -m sentidb.cli mm-account --app-db {app_db.as_posix()} --init admin")
        print(f"  python -m sentidb.cli mm-login admin --store {target.as_posix()}"
              f" --app-db {app_db.as_posix()}")
        print(f"  python -m sentidb.cli mm-hybrid --store {target.as_posix()}"
              f" --app-db {app_db.as_posix()} --follower u1"
              f" --min-voteup 100 --query \"这句话\" -k 3 --explain")
        print("  （或者建库时加 --bootstrap，让本脚本替你把前两步做完）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
