"""按**功能块**跑测试：改哪儿就只跑那一块，不再一言不合跑全量。

## 为什么有这个东西

全量 117 个文件跑一轮 8–25 分钟（实测：本机安静时 8 分 24 秒，有两个子 agent 抢 CPU 时
24 分 46 秒）。而一次改动通常只碰到 1–2 块。**等全量的时间比写代码还长**，于是要么浪费
时间，要么为了省时间少验证——两头都坏。

所以把 117 个文件按"守的是什么"切成 9 块（见 `BLOCKS`），并给出一张
**源码 → 块**的反查表（见 `SOURCE_BLOCKS`）。用法：

```powershell
$env:PYTHONPATH='src'
python scripts/test_block.py --list                  # 看有哪几块、各多少文件
python scripts/test_block.py storage                 # 跑"存储/提交"块
python scripts/test_block.py storage -x -q           # 后面的参数原样转给 pytest
python scripts/test_block.py --for src/sentidb/storage/row_segment.py   # 反查该跑哪块（只打印）
python scripts/test_block.py --for src/sentidb/fastjson.py --run        # 反查并直接跑
python scripts/test_block.py --no-slow all           # 全量，但跳过天生慢的那几个文件
```

## 两条纪律

1. **块内必须能独立跑通**：块是按"同一个不变量"切的，不是按目录切的。若某块单跑红、全量绿
   （用例之间有隐含顺序依赖），那是**块切错了**，先修分类再跑。
2. **收口（提交前 / 交付前）仍然跑全量**：分块是为了内循环快，不是为了少验证。全量建议
   加 `-n auto`（装了 `pytest-xdist` 就自动带上）。

## 块是怎么切出来的

判据是**"哪一处代码坏了，哪些文件会红"**：一个块 = 一组守同一个不变量的文件。所以
`multimodel.py` 这种中心模块会命中好几块（见 `SOURCE_BLOCKS` 的顺序：命中即停的规则不适合
这里，中心模块**故意**列多个块）。
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"

#: 块名 → (一句话说明, 文件清单)。文件按**守的不变量**分组，不按目录。
BLOCKS: dict[str, tuple[str, tuple[str, ...]]] = {
    "storage": (
        "段 / 提交点 / 墓碑 / 向量投影 / B+ 树 / 行段读写（脏数据与崩溃语义都在这儿）",
        ("test_row_segment.py", "test_row_merge.py", "test_row_projection.py",
         "test_row_temporality.py", "test_btree_file.py", "test_segment_kind.py",
         "test_unified_commit.py", "test_batch_commit.py", "test_commit_point.py",
         "test_as_of.py", "test_versions_log.py", "test_vector_ids.py",
         "test_vector_dead_log.py", "test_edge_tombstones.py",
         "test_visibility.py", "test_delete_many.py", "test_parallel.py", "test_columnar.py", "test_row_blocks.py", "test_row_encoding.py", "test_engine_fold.py",
         "test_engine_readat_rows.py", "test_engine_export.py", "test_index_order.py"),
    ),
    "multimodel": (
        "多模型库的门面与三面一致性（行/向量/图对得上、快照/恢复、批量提交）",
        ("test_mm_facade.py", "test_multimodel_query.py", "test_multimodel_textless.py",
         "test_mm_verify.py", "test_mm_verify_scope.py", "test_m1_acceptance.py",
         "test_three_models_export.py", "test_snapshot.py", "test_m6_restore.py",
         "test_m6_batch.py", "test_m6_stale.py"),
    ),
    "relational": (
        "关系侧：取数 / 谓词 / 投影 / 连接 / 事务 / 计划器",
        ("test_relational_engine.py", "test_relational_loader.py",
         "test_relational_planner.py", "test_relational_schema.py",
         "test_relational_tx.py", "test_executor.py", "test_executor_pk.py",
         "test_join.py", "test_join_exec.py", "test_querylang.py",
         "test_predicate.py", "test_predicate_range.py", "test_in_set.py",
         "test_t07_projection.py"),
    ),
    "query": (
        "混合查询 / 向量检索 / 代价模型 / 解释计划（名次与读数都在这儿）",
        ("test_query_face.py", "test_hybrid_follower.py", "test_query_side_encoding.py",
         "test_m3_literal_similar.py", "test_m3c_random.py", "test_m3c_defect.py",
         "test_optimizer_cost.py", "test_optimizer_plan.py", "test_stats_to_planner.py",
         "test_plan_advisory.py", "test_oracle.py"),
    ),
    "graph": (
        "图侧：邻接 / 多跳 / 最短路 / 图统计 / 子图导出",
        ("test_graph_segment.py", "test_m4_graph_stats.py", "test_m4_subgraph_export.py",
         "test_loader_seal.py"),
    ),
    "mmcmd": (
        "命令层：`mm-*` 的参数门、输出形状、退出码（含 profile / expect / stats 的派生快照）",
        ("test_cli.py", "test_mm_profile.py", "test_mm_explain.py", "test_mm_agg.py",
         "test_mm_events.py", "test_mm_events_window.py", "test_m5_event_entity.py",
         "test_t12_event_condition.py", "test_history.py", "test_status_version.py",
         "test_mm_export.py", "test_mm_import.py", "test_mm_import_embedding_alias.py",
         "test_mm_rebuild.py", "test_mm_rekey.py", "test_mm_repro.py", "test_mm_compact.py",
         "test_front_bulk.py", "test_readme_mm_commands.py"),
    ),
    "corpus": (
        "采集 / 语料 / 翻译 / 结果制品",
        ("test_corpus_cli.py", "test_corpus_cookie.py", "test_crawl_throttle.py",
         "test_c2_source.py", "test_result.py", "test_translate.py", "test_hashing.py",
         "test_bge.py"),
    ),
    "auth": (
        "工作区 / 成员 / 配额 / 会话 / 审计 / 研究台（`--json` 与权限门）",
        ("test_authz.py", "test_appdb.py", "test_session.py", "test_member.py",
         "test_workspace.py", "test_workspace_pin.py", "test_quota.py", "test_request.py",
         "test_m7_account.py", "test_m7_anonymous.py", "test_m7_audit.py",
         "test_m7_governance.py", "test_m7_help.py", "test_m7_json.py",
         "test_m7_title.py", "test_admin_read.py", "test_ui.py", "test_ui_export.py",
         "test_ui_read_only.py"),
    ),
    "infra": (
        "身份 / JSON 解码 / 文档引用 / 决策记录 / 冒烟 / 锁 / 变异锚点",
        ("test_identity.py", "test_fastjson.py", "test_doc_references.py",
         "test_decisions_format.py", "test_reports.py", "test_smoke.py",
         "test_state_digest.py", "test_mutation_anchors.py", "test_mm_lock.py",
         "test_demo_bootstrap.py", "test_i_model.py", "test_cascade.py",
         "test_quantile_consistency.py"),
    ),
}

#: 天生慢的文件（实测来自 `_scratch/perf/find_hang.log` 的逐文件耗时）。`--no-slow` 会跳过。
SLOW = ("test_btree_file.py", "test_mm_profile.py", "test_admin_read.py", "test_authz.py",
        "test_relational_loader.py", "test_mm_verify.py")

#: 源码 → 该跑哪些块。**顺序无关**：中心模块故意列多块（`multimodel.py` 一处坏了，
#: 五个块都会红）。目录前缀匹配即可（`src/sentidb/storage/` 命中下面 owner 那几条）。
SOURCE_BLOCKS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("src/sentidb/storage/", ("storage", "multimodel", "graph")),
    ("src/sentidb/index/", ("storage", "query")),
    ("src/sentidb/relational/", ("relational",)),
    ("src/sentidb/optimizer/", ("query",)),
    ("src/sentidb/mmcmd/profile.py", ("mmcmd",)),
    ("src/sentidb/mmcmd/events.py", ("mmcmd",)),
    ("src/sentidb/mmcmd/", ("mmcmd",)),
    ("src/sentidb/ui/", ("auth",)),
    ("src/sentidb/identity.py", ("infra", "storage", "relational")),
    ("src/sentidb/fastjson.py", ("infra",)),
    ("src/sentidb/derived_cache.py", ("mmcmd",)),
    ("src/sentidb/parallel.py", ("multimodel", "mmcmd")),
    ("src/sentidb/defects.py", ("mmcmd", "multimodel")),
    ("src/sentidb/multimodel.py", ("multimodel", "storage", "relational", "query", "graph")),
    ("src/sentidb/cli.py", ("mmcmd", "relational", "query", "auth")),
    ("src/sentidb/appdb.py", ("auth",)),
    ("src/sentidb/corpus.py", ("corpus",)),
    ("src/sentidb/", ("multimodel", "mmcmd")),
)


def _files(block: str) -> list[Path]:
    return [TESTS / name for name in BLOCKS[block][1]]


def _blocks_for(paths: list[str]) -> list[str]:
    """源码路径 → 块名（按 `SOURCE_BLOCKS` 前缀匹配，命中即停）。"""
    picked: list[str] = []
    for raw in paths:
        text = raw.replace("\\", "/")
        hit = None
        for prefix, blocks in SOURCE_BLOCKS:
            if text.startswith(prefix) or f"/{prefix}" in f"/{text}":
                hit = blocks
                break
        if hit is None:
            print(f"  ⚠️ {raw} 没在 SOURCE_BLOCKS 里认出来（先按最保守处理：multimodel + mmcmd）")
            hit = ("multimodel", "mmcmd")
        for block in hit:
            if block not in picked:
                picked.append(block)
    return picked


def _pytest_args(block_files: list[Path], extra: list[str], no_slow: bool,
                 parallel: bool) -> list[str]:
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    if parallel and importlib.util.find_spec("xdist") is not None:
        argv += ["-n", "auto", "--dist", "loadscope"]
    for path in block_files:
        if no_slow and path.name in SLOW:
            continue
        argv.append(str(path.relative_to(ROOT)))
    return argv + extra


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0
    if argv[0] == "--list":
        total = 0
        for name, (blurb, names) in BLOCKS.items():
            total += len(names)
            print(f"{name:11s} {len(names):3d} 个文件  {blurb}")
        print(f"\n合计 {total} 个文件（`all` = 全部块）")
        return 0
    if argv[0] == "--for":
        paths = [item for item in argv[1:] if not item.startswith("-") and item != "--run"]
        blocks = _blocks_for(paths)
        print("该跑这几块：" + " / ".join(blocks))
        for block in blocks:
            print(f"  python scripts/test_block.py {block}")
        if "--run" in argv:
            return _run(blocks, [], no_slow=False, parallel=True)
        return 0

    no_slow = "--no-slow" in argv
    serial = "--serial" in argv
    extra = [item for item in argv if item in {"-x", "--lf", "--tb=short", "--tb=long",
                                               "-vv", "-s"}]
    wanted = [item for item in argv if not item.startswith("-")]
    if wanted and wanted[0] == "all":
        blocks = list(BLOCKS)
    else:
        blocks = wanted
    unknown = [block for block in blocks if block not in BLOCKS]
    if unknown:
        print(f"没有这些块：{unknown}；可用：{' / '.join(BLOCKS)}")
        return 2
    return _run(blocks, extra, no_slow=no_slow, parallel=not serial)


def _run(blocks: list[str], extra: list[str], *, no_slow: bool, parallel: bool) -> int:
    files: list[Path] = []
    for block in blocks:
        files.extend(_files(block))
    seen, unique = set(), []
    for path in files:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    missing = [path.name for path in unique if not path.is_file()]
    if missing:
        print(f"⚠️ 这些文件不在 tests/ 下（块表过时了，请更新 test_block.py）：{missing}")
    command = _pytest_args([p for p in unique if p.is_file()], extra, no_slow, parallel)
    print(f"# 块：{' / '.join(blocks)}　文件 {len(unique)} 个　"
          f"（{'并行' if '-n' in command else '串行'}）")
    print("  " + " ".join(command[1:]))
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
