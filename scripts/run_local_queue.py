#!/usr/bin/env python
"""**本地任务队列的执行器** ✓ —— 一条命令按顺序跑完"不需要网络"的那些验收。

## 为什么要有它

爬虫随时可能因为**风控**停下 ✓，而停下之后**大部分工作其实不需要网络** ✓：
关系库重建、参照完整性、多模型迁移、全量测试、四查 —— 全是本地的 ✓。
把它们串成一个有序队列，就不必每次靠人记"下一步该跑哪条" ✓。

## 用法

    python scripts/run_local_queue.py              # **干跑**（默认 ✓）：只打印要做的事
    python scripts/run_local_queue.py --apply      # 真的跑
    python scripts/run_local_queue.py --apply --from 3    # 从第 3 步开始（断点续跑 ✓）
    python scripts/run_local_queue.py --apply --only 5    # 只跑第 5 步

## 队列里**没有**爬虫

续爬是**唯一**需要网络的一步 ✓，所以它**不在**这个队列里 ✗（默认永远不会
碰网络 ✓）。它的命令印在最后 ✓，要跑得你自己来 ✓。

## 每一步都带"该怎么读结果"

判据写死在下面 `expect` 那一格 ✓ —— 红了要**先看它是不是"数据长了"**（现场读数 ✗）
还是**真的坏了** ✓（本仓库反复栽的那一类 ✓）。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

#: 队列：`(说明, 命令, 期望怎么看)` ✓ —— **按依赖排序** ✓，每一步都能单独跑 ✓。
STEPS: list[tuple[str, list[str], str]] = [
    ("断点续爬体检（有没有丢数据）",
     [PY, "scripts/crawl_resume_check.py", "--strict"],
     "要 `没有丢数据` ✓；`gone 没有文件` 有若干条是**正常**的 ✓（404/410 那条分支不写文件）"),
    ("重建关系库（把新抓的原始数据装进来）",
     [PY, "scripts/build_relational_db.py"],
     "结尾会打印七张表的行数 ✓。**它跟文档里的旧数字不一样是正常的** ✓"
     "（那是一份现场读数 ✗）—— 只看有没有报错 ✓"),
    ("参照完整性（R6 的 J1/J2）",
     [PY, "scripts/referential_integrity.py", "--strict"],
     "`必须为 0 的那几条合计：0` ✓；孤儿评论 2026-10-11 的读数是 **59 / 37,236** ✓"
     "（P1 之前是 27,322 ✗）—— 剩下那 59 条指向的回答在知乎上真的没了 ✓"),
    ("多模型迁移（关系库 → 自研引擎）",
     [PY, "scripts/migrate_line5_task14.py", "--keep", "build/mm_real_v3"],
     "要 `四条判据全过：True` ✓。判据 1 = 七张表行数一致 ✓、2 = 抽一个实体逐条验投影 ✓、"
     "3 = 与 SQLite oracle **逐行相同** ✓、4 = 每个实体都过「写一个实体」的入口 ✓"),
    ("全量测试",
     [PY, "-m", "pytest", "-q"],
     "要 `0 failed` ✓。⚠️ 红了先分辨：**真数据用例**的失败多半是「现场读数大了」✗"
     "（那时改判据、不要改库 ✓），而**单元用例**的失败才是真问题 ✓"),
    ("四查（悬挂引用 / src 无 MUT / 工作树干净 / 锚点守卫）",
     [PY, "scripts/check_doc_references.py"],
     "① 要 `没有悬空引用` ✓"),
    ("四查之二：src/ 里不许有 MUT 标记",
     [PY, "-c", "import subprocess,sys; out=subprocess.run(['git','grep','-n','MUT','--','src/'],"
                "capture_output=True,text=True).stdout.strip();"
                "print(out or 'src/ 无 MUT ✓');sys.exit(1 if out else 0)"],
     "要 `src/ 无 MUT ✓` ✓（变异体的标记不许留在源码里 ✓）"),
    ("四查之三：工作树干净",
     [PY, "-c", "import subprocess,sys; out=subprocess.run(['git','status','--porcelain'],"
                "capture_output=True,text=True).stdout.strip();"
                "print(out or '工作树干净 ✓');sys.exit(1 if out else 0)"],
     "要干净 ✓。**有改动是正常的** ✓（你正在做事 ✓）—— 这一条只在「收尾提交前」有意义 ✓"),
    ("四查之四：变异锚点守卫",
     [PY, "-m", "pytest", "tests/test_mutation_anchors.py", "-q"],
     "要全过 ✓。⚠️ 它红了说明**你改了源码里被变异脚本当锚点的行** ✓ —— "
     "同步锚点之后**必须重跑那几个变异体** ✓（绿的 --check 只证明文字对上了 ✓）"),
]

#: 唯一需要网络的那一步 ✓ —— **不自动跑** ✗，只印出来 ✓。
CRAWL_HINT = """
────────────────────────────────────────────────────────────
⚠️ 需要网络的只有这一步（**本队列永远不会替你跑它** ✗）：

    cd {root}
    python scripts\\crawl_poller.py --kinds answer_detail,profile --hours 24 --interval 600

前置条件：`data/.zhihu_cookie` 里得是**能用的** cookie ✓（被风控时它会以退出码 2
停下并提示换 cookie ✓ —— 那时**别反复重试** ✗，去浏览器里把验证过掉再来 ✓）。

当前口径内进度：done {done:,} / pending {pending:,}（明细由当时的进度探针查 ✓，未入库）
────────────────────────────────────────────────────────────
"""


def _progress() -> tuple[int, int]:
    """口径内进度 ✓（读不到就当 0 ✓ —— 队列不该因为差一个读数就跑不起来 ✓）。"""
    import sqlite3

    db = ROOT / "data" / "crawl" / "state.db"
    if not db.is_file():
        return 0, 0
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        both = "kind IN ('answer_detail','profile')"
        done = con.execute(f"SELECT COUNT(*) FROM tasks WHERE state='done' AND {both}").fetchone()[0]
        pend = con.execute(f"SELECT COUNT(*) FROM tasks WHERE state='pending' AND {both}").fetchone()[0]
    finally:
        con.close()
    return done, pend


def main() -> int:
    ap = argparse.ArgumentParser(description="本地任务队列（不需要网络 ✓）")
    ap.add_argument("--apply", action="store_true", help="真的跑（默认只打印 ✓）")
    ap.add_argument("--from", dest="start", type=int, default=1, help="从第几步开始（1 起 ✓）")
    ap.add_argument("--only", type=int, default=None, help="只跑这一步")
    args = ap.parse_args()

    total = len(STEPS)
    chosen = [args.only] if args.only else list(range(args.start, total + 1))
    print(f"本地任务队列：共 {total} 步；本次要跑 {chosen}")
    if not args.apply:
        print("（**干跑** ✓ —— 要看真结果加 `--apply` ✓）\n")

    results: list[tuple[int, str, int | None]] = []
    for i, (title, cmd, expect) in enumerate(STEPS, 1):
        if i not in chosen:
            continue
        print(f"\n{'=' * 72}\n第 {i}/{total} 步：{title}\n{'=' * 72}")
        print("  $ " + " ".join(str(c) for c in cmd))
        print("  怎么看结果：" + expect)
        if not args.apply:
            results.append((i, title, None))
            continue
        started = time.time()
        code = subprocess.run(cmd, cwd=ROOT).returncode
        took = time.time() - started
        print(f"  ⇒ 退出码 {code}（{took:.1f} 秒）"
              + ("  ✓" if code == 0 else "  ✗ **这一步没过**"))
        results.append((i, title, code))

    print(f"\n{'=' * 72}\n小结\n{'=' * 72}")
    for i, title, code in results:
        mark = "干跑" if code is None else ("过 ✓" if code == 0 else "**没过 ✗**")
        print(f"  {i:>2}. {mark:<8} {title}")

    done, pend = _progress()
    print(CRAWL_HINT.format(root=ROOT, done=done, pending=pend))
    bad = [i for i, _t, c in results if c not in (None, 0)]
    if bad:
        print(f"⚠️ 第 {bad} 步没过 —— **先分辨**是「现场读数大了」✗ 还是真坏了 ✓")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
