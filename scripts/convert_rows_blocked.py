"""把一份**库副本**的行段转成块级压缩（`zlib-blocks`），并逐条对拍。

用法：

```powershell
$env:PYTHONPATH='src'
python scripts/convert_rows_blocked.py convert <库目录>     # 就地把该库的行段换成压缩格式
python scripts/convert_rows_blocked.py compare <原库> <压缩库>
```

## 为什么不能只改文件字节

`commit.json` 里记着**每个投影文件的精确字节长度**（`lengths`）。压缩后长度全变了，
所以转换必须三步：① 逐 kind 读旧行段的**全部行**（`read_raw`，绕过墓碑，保持行号）；
② 写一份压缩段到 `<kind>.rows.new` 再 `os.replace` 覆盖（**不动 `.del`**）；
③ 用 store 自己的 `_write_commit()` 把新长度写回提交点（`head` / `seq` / `committed_rows`
一格不动）。

⚠️ **只对副本用**：`head` 不变而字节变了，这不是"一次提交"，在真库上做等于伪造历史。
真要翻默认，得做成一次带格式版本号的正规迁移。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentidb.multimodel import MultiModelStore, ROW_SUFFIX          # noqa: E402
from sentidb.storage.row_segment import RowSegment                 # noqa: E402
from sentidb.storage import row_blocks                             # noqa: E402


def convert(store_path: Path) -> int:
    store_path = Path(store_path)
    probe = MultiModelStore(store_path, recover="report")
    try:
        kinds = [kind for kind in probe.kinds()
                 if (store_path / f"{kind}{ROW_SUFFIX}").is_file()]
        rows_before = {kind: int(probe.rows_in(kind)) for kind in kinds}
    finally:
        probe.close()

    print(f"要转换 {len(kinds)} 个行段：{', '.join(kinds)}")
    sizes: dict[str, int] = {}
    for kind in kinds:
        path = store_path / f"{kind}{ROW_SUFFIX}"
        old_bytes = path.stat().st_size
        old = RowSegment(path, create=False)
        try:
            payloads = [old.read_raw(index) for index in range(len(old))]
        finally:
            old.close()
        staged = path.with_suffix(path.suffix + ".new")
        staged.unlink(missing_ok=True)
        fresh = RowSegment(staged, create=True, blocked=True)
        try:
            for payload in payloads:
                fresh.append(payload)
        finally:
            fresh.close()
        os.replace(staged, path)
        sizes[path.name] = path.stat().st_size
        print(f"  {kind:9s} {len(payloads):6d} 行  {old_bytes/1e6:7.2f} → "
              f"{sizes[path.name]/1e6:6.2f} MB ({sizes[path.name]/old_bytes:.3f}×)")

    # 提交点：只换 lengths 里那几个行段条目（`head` / `seq` / `committed_rows` 一格不动）
    store = MultiModelStore(store_path, recover="report")
    try:
        merged = {**store._committed.lengths, **sizes}
        store._committed = replace(store._committed, lengths=merged)
        store._write_commit(store._committed)
    finally:
        store.close()

    # 转换后必须还能正常开、行数不变
    again = MultiModelStore(store_path)
    try:
        bad = [kind for kind in kinds if int(again.rows_in(kind)) != rows_before[kind]]
        print(f"复查：行数不变 {'✅' if not bad else f'❌ {bad}'}")
        return 0 if not bad else 1
    finally:
        again.close()


def compare(raw_path: Path, blocked_path: Path) -> int:
    """逐条比：行、verify、列统计、profile 读数；再比体积与耗时。"""
    sys.path.insert(0, str(ROOT / "src"))
    import re

    from sentidb.mmcmd import profile as profile_module

    def open_store(path: Path) -> MultiModelStore:
        return MultiModelStore(path, recover="report")

    def normalize(payload, marker: Path) -> str:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        text = text.replace(json.dumps(str(marker))[1:-1], "<store>")
        for field in ("first", "last", "span_seconds", "analyzed_at", "seconds"):
            text = re.sub('"' + field + '": -?[0-9.eE+]+',
                          '"' + field + '": <volatile>', text)
        return text

    raw = open_store(raw_path)
    blocked = open_store(blocked_path)
    problems: list[str] = []
    try:
        kinds = [kind for kind in raw.kinds()
                 if (raw_path / f"{kind}{ROW_SUFFIX}").is_file()]
        # 1) 逐行
        for kind in kinds:
            started = time.perf_counter()
            left = raw.all_rows(kind)
            left_ms = (time.perf_counter() - started) * 1000
            started = time.perf_counter()
            right = blocked.all_rows(kind)
            right_ms = (time.perf_counter() - started) * 1000
            same = left == right
            print(f"  行 {kind:9s} {len(left):6d} 行  all_rows "
                  f"{left_ms:6.0f} → {right_ms:6.0f} ms  {'SAME' if same else 'DIFF'}")
            if not same:
                problems.append(f"{kind}.all_rows")
        # 2) verify
        started = time.perf_counter()
        raw_report = raw.verify()
        raw_ms = (time.perf_counter() - started) * 1000
        started = time.perf_counter()
        blocked_report = blocked.verify()
        blocked_ms = (time.perf_counter() - started) * 1000
        same = raw_report.ok == blocked_report.ok
        print(f"  verify      ok {raw_report.ok} → {blocked_report.ok}  "
              f"{raw_ms:6.0f} → {blocked_ms:6.0f} ms  {'SAME' if same else 'DIFF'}")
        if not same:
            problems.append("verify")
        # 3) 列统计（mm-stats 与查询规划共用）
        def flatten(store):
            stats = store.column_statistics()
            out = {"n_docs": int(stats.n_docs), "n_live": int(stats.n_live),
                   "n_deleted": int(stats.n_deleted), "columns": {}}
            for (kind, column), histogram in sorted(stats.columns.items()):
                out["columns"][f"{kind}.{column}"] = [
                    int(histogram.n_rows), int(histogram.n_distinct),
                    bool(histogram.integral), histogram.kind]
            return out
        if flatten(raw) != flatten(blocked):
            problems.append("column_statistics")
        print(f"  列统计      {'SAME' if 'column_statistics' not in problems else 'DIFF'}")
        # 4) profile 读数
        started = time.perf_counter()
        raw_readings = profile_module.readings(raw)
        raw_r_ms = (time.perf_counter() - started) * 1000
        started = time.perf_counter()
        blocked_readings = profile_module.readings(blocked)
        blocked_r_ms = (time.perf_counter() - started) * 1000
        same = normalize(raw_readings, raw_path) == normalize(blocked_readings, blocked_path)
        print(f"  profile     读数 {raw_r_ms:6.0f} → {blocked_r_ms:6.0f} ms  "
              f"{'SAME' if same else 'DIFF'}")
        if not same:
            problems.append("profile.readings")
        # 5) 体积
        raw_bytes = sum((raw_path / name).stat().st_size for name in os.listdir(raw_path))
        blocked_bytes = sum((blocked_path / name).stat().st_size
                            for name in os.listdir(blocked_path))
        print(f"  整库体积    {raw_bytes/1e6:7.1f} → {blocked_bytes/1e6:7.1f} MB "
              f"({blocked_bytes/raw_bytes:.3f}×)")
        print(f"  （块大小 {row_blocks.BLOCK_SIZE} B，zlib level {row_blocks.ZLIB_LEVEL}）")
    finally:
        raw.close()
        blocked.close()
    if problems:
        print(f"\n!! 有差异：{problems}")
        return 1
    print("\n全部相同（行 / verify / 列统计 / profile 读数）。")
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "convert":
        return convert(Path(argv[1]))
    if argv[0] == "compare":
        return compare(Path(argv[1]), Path(argv[2]))
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
