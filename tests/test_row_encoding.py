"""行段**块级压缩**（`zlib-blocks`）的端到端判据：与 `json` 编码**逐条命令输出相同**。

## 为什么必须有这一组

压缩段的读路径（`storage/row_blocks.py`）与旧段是**两条实现**：旧段扫"长度前缀"，压缩段
扫"块头 + 解压 + 长度前缀"。它们必须给出同一批行、同一个行号、同一条墓碑语义——否则
`mm-profile` 的空值率、`mm-stats` 的直方图、`mm-relational` 的行都会悄悄变。

`test_row_blocks.py` 已经钉住了"块格式本身"（round-trip / 残尾 / truncate）；这一组钉的是
**接到库上之后**那一段：`create(row_encoding=...)` → 写 → `all_rows` → 三条命令的输出。

## 判据的取法

两边各建一个库（同样的行、同样的顺序），命令输出里只有"库路径 / store_id"这几行会不同，
其余必须逐字相同。所以比较前把绝对路径与 12 位 store_id 抹成占位符。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore, ROW_ENCODING_BLOCKS, ROW_ENCODING_JSON

ROOT = Path(__file__).resolve().parents[1]
KINDS_ROWS = {
    "question": [{"src_id": str(1000 + index), "title": f"问题{index}"} for index in range(6)],
    "answer": [
        {"src_id": str(2000 + index),
         "question_id": str(1000 + index % 6),
         "author_id": "a" * 32,
         "voteup_count": index * 3,
         # 一条超 8 KB 的行：压缩段必须让它独占一块、不拆行
         "body_text": ("长正文" * 3000) if index == 2 else f"正文{index}"}
        for index in range(6)
    ],
}


def _build(path: Path, encoding: str) -> MultiModelStore:
    store = MultiModelStore(path)
    store.create({kind: tuple(rows[0]) for kind, rows in KINDS_ROWS.items()},
                 indexes={"answer": ("question_id",)},   # src_id 是主键，不许再声明成二级索引
                 row_encoding=encoding)
    for kind, rows in KINDS_ROWS.items():
        for row in rows:
            key = EntityKey(kind, row["src_id"])
            store.put_row(key, row)
    store.close()
    return MultiModelStore(path)


@pytest.fixture()
def pair(tmp_path):
    raw_path = tmp_path / "raw" / "mm"
    blocked_path = tmp_path / "blocked" / "mm"
    for path in (raw_path, blocked_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    _build(raw_path, ROW_ENCODING_JSON)
    _build(blocked_path, ROW_ENCODING_BLOCKS)
    raw = MultiModelStore(raw_path)
    blocked = MultiModelStore(blocked_path)
    try:
        yield raw, blocked
    finally:
        raw.close()
        blocked.close()


def test_the_blocked_store_says_so_in_its_schema(tmp_path):
    """`row_encoding` **只在非缺省时**写进 schema.json（缺省不写 ⇒ 老快照字节不变）。"""
    raw_dir = tmp_path / "raw" / "mm"
    blocked_dir = tmp_path / "blocked" / "mm"
    for path in (raw_dir, blocked_dir):
        path.parent.mkdir(parents=True, exist_ok=True)
    _build(raw_dir, ROW_ENCODING_JSON)
    _build(blocked_dir, ROW_ENCODING_BLOCKS)
    raw_meta = json.loads((raw_dir / "schema.json").read_text(encoding="utf-8"))
    blocked_meta = json.loads((blocked_dir / "schema.json").read_text(encoding="utf-8"))
    assert "row_encoding" not in raw_meta, "缺省编码不许写进 schema.json（快照会因此变字节）"
    assert blocked_meta["row_encoding"] == ROW_ENCODING_BLOCKS
    # 两种编码的列声明必须一致（同一个 schema，只有行段编码不同）
    assert raw_meta["columns"] == blocked_meta["columns"]


def test_both_encodings_report_the_same_rows(pair):
    """`rows_in` / `live_rows` / `all_rows` 两边逐条相同（含那条 9 KB 的行）。"""
    raw, blocked = pair
    for kind in KINDS_ROWS:
        assert raw.rows_in(kind) == blocked.rows_in(kind) == len(KINDS_ROWS[kind])
        assert raw.live_rows(kind) == blocked.live_rows(kind)
        assert raw.all_rows(kind) == blocked.all_rows(kind), f"{kind} 的行不一样"
    # 单行超块大小的那一行也要原样
    big = blocked.get_row(EntityKey("answer", "2002"))
    assert big is not None and len(big["body_text"]) == 3 * 3000   # "长正文" x 3000


def test_the_blocked_segment_is_actually_compressed(pair):
    """压缩段的文件以 `SDBRB1\\n` 开头、且**明显更小**；旧段仍是裸行流（不带魔数）。"""
    raw, blocked = pair
    raw_bytes = (raw.path / "answer.rows").read_bytes()
    blocked_bytes = (blocked.path / "answer.rows").read_bytes()
    assert blocked_bytes.startswith(b"SDBRB1\n")
    assert not raw_bytes.startswith(b"SDBRB1\n")
    assert len(blocked_bytes) < len(raw_bytes), "压缩段居然不比原格式小"


def test_deleting_a_row_works_the_same_way(pair):
    """墓碑语义同一条：删掉之后再读，`read` 给 `None`、`all_rows` 不再列出它。"""
    raw, blocked = pair
    key = EntityKey("answer", "2001")
    for store in (raw, blocked):
        assert store.delete_many([key]) == [1]
        assert store.get_row(key) is None
        assert key not in [item[0] for item in store.all_rows("answer")]


def _strip_paths(payload, marker: str):
    """抹掉"只与路径 / 墙钟有关"的格，其余逐字保留（用来比两个库的读数）。

    为什么还要抹墙钟：观测窗的 `first` / `last` / `span_seconds` 来自**写库那一刻的时间戳**，
    而两个库是先后建的（可能跨秒）⇒ 那三格会差 1 秒。那是测试数据噪声，不是编码差异；
    把它们换成占位符之后，剩下的每一格都必须是**行数据本身**决定的。
    """
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    # Windows 路径在 JSON 里是双反斜杠：用 json 编码后的形态去替换，别拿原始 str 去 replace
    text = text.replace(json.dumps(str(marker))[1:-1], "<store>")
    for field in ("first", "last", "span_seconds"):
        text = re.sub('"' + field + '": -?[0-9]+', '"' + field + '": <wallclock>', text)
    return text


@pytest.mark.parametrize("kind", [None, "answer"])
def test_readings_are_identical_for_both_encodings(pair, kind):
    """mmcmd.profile.readings() 这份完整读数在两种编码上**逐字段相同**。

    为什么比 readings 而不是比命令的 stdout：命令行要过 app.db 的登录/权限门（本机测试库没有
    会话），而 readings 正是那条命令要打印的东西 —— 它相同，输出就相同。
    """
    from sentidb.mmcmd import profile

    import contextlib

    raw, blocked = pair
    got_raw = profile.readings(raw)
    got_blocked = profile.readings(blocked)
    assert _strip_paths(got_raw, raw.path) == _strip_paths(got_blocked, blocked.path)


def test_column_statistics_are_identical_for_both_encodings(pair):
    """column_statistics()（mm-stats 与查询规划共用的那份）两边逐格相同。"""
    raw, blocked = pair

    def flatten(store):
        stats = store.column_statistics()
        out = {"n_docs": int(stats.n_docs), "n_live": int(stats.n_live),
               "n_deleted": int(stats.n_deleted)}
        for (kind, column), histogram in sorted(stats.columns.items()):
            out[f"{kind}.{column}"] = {
                "n_rows": int(histogram.n_rows),
                "n_distinct": int(histogram.n_distinct),
                "integral": bool(histogram.integral),
            }
        return out

    assert flatten(raw) == flatten(blocked)


def test_the_compressed_store_is_smaller_overall(pair):
    """整库体积对比（只报读数，不断言倍数——样本很小）。"""
    raw, blocked = pair
    raw_bytes = sum(path.stat().st_size for path in raw.path.glob("*.rows"))
    blocked_bytes = sum(path.stat().st_size for path in blocked.path.glob("*.rows"))
    print(f"\n行段合计：json {raw_bytes} B → zlib-blocks {blocked_bytes} B "
          f"({blocked_bytes / raw_bytes:.3f}×)")
    assert blocked_bytes < raw_bytes
