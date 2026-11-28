"""列式旁路的**命令级**验收台：同一条命令，列存开 / 关，stdout 必须逐字节相同。

`scripts/col_equiv.py` 比的是**列级读数**（n_rows / 有效值 / 不同值 / min-max-sum / 排序哈希），
这个台子比的是**整条命令的输出**——两层都要，因为列级相同不等于聚合口径相同（分位数、桶边界、
类型标签都可能在中途分岔）。

用法：

```powershell
$env:PYTHONPATH='src'
python scripts/col_accept.py                 # 大库，默认九条命令，各跑一遍 on/off
python scripts/col_accept.py --rounds 2      # 每侧两轮取最小
python scripts/col_accept.py --store _scratch/zone500bge/mm --app-db _scratch/zone500bge/app.db
python scripts/col_accept.py --cold          # 每轮先清空列存与派生快照（量"首次建"的代价）
```

判据：每条命令两侧 stdout 的 sha256 相同 **且** 退出码相同；有任何差异 ⇒ 非 0 退出。

⚠️ 它**只用只读命令**：写命令会让 `head` 变，两侧就不可比了（那属于另一类判据）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: 只用只读命令：`head` 不变，两侧才好比。
CASES: tuple[tuple[str, list[str]], ...] = (
    ("info", ["mm-info"]),
    ("stats", ["mm-stats"]),
    ("stats-json", ["mm-stats", "--json"]),
    ("profile-answer", ["mm-profile", "--kind", "answer"]),
    ("profile-user", ["mm-profile", "--kind", "user"]),
    ("profile-json", ["mm-profile", "--json"]),
    ("rel-select", ["mm-relational", "--kind", "answer", "--limit", "10"]),
    ("rel-where", ["mm-relational", "--kind", "answer",
                   "--where", "voteup_count > 100", "--limit", "10"]),
    ("timeline", ["mm-timeline", "--kind", "answer", "--limit", "5"]),
)


def _purge() -> None:
    """清掉两份派生缓存（列存 + 文本快照），量"首次建"的代价时用。"""
    code = ("import sys; sys.path.insert(0, r'%s');"
            "from sentidb import columnar_cache; columnar_cache.purge()"
            % (ROOT / "src"))
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True)
    import shutil
    import tempfile
    shutil.rmtree(Path(tempfile.gettempdir()) / "sentidb-derived", ignore_errors=True)


def _run(argv: list[str], store: str, app_db: str, *, columnar: bool) -> tuple[int, str, int]:
    env = {key: value for key, value in os.environ.items()
           if key not in {"SENTIDB_NO_COLUMNAR", "SENTIDB_NO_PARALLEL",
                          "SENTIDB_NO_DERIVED_CACHE"}}
    env["PYTHONPATH"] = str(ROOT / "src")
    if not columnar:
        env["SENTIDB_NO_COLUMNAR"] = "1"
    started = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "sentidb.cli", *argv,
                           "--store", store, "--app-db", app_db],
                          cwd=ROOT, capture_output=True, text=True, env=env)
    spent = round((time.perf_counter() - started) * 1000)
    payload = hashlib.sha256(done.stdout.encode("utf-8")).hexdigest()[:16]
    return done.returncode, payload, spent


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", default=str(ROOT / "_scratch/bge_full/mm"))
    parser.add_argument("--app-db", default=str(ROOT / "_scratch/bge_full/app.db"))
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--cold", action="store_true", help="每轮先清列存与文本快照")
    parser.add_argument("--only", default=None, help="只跑某一条（按名字前缀）")
    args = parser.parse_args(argv)

    print(f"{'case':15s} {'off(ms)':>8s} {'on(ms)':>8s} {'diff':>8s}  {'rc':>5s}  输出")
    failures: list[str] = []
    for name, command in CASES:
        if args.only and not name.startswith(args.only):
            continue
        off_ms = on_ms = None
        off_hash = on_hash = None
        off_rc = on_rc = None
        for _ in range(max(1, args.rounds)):
            if args.cold:
                _purge()
            off_rc, off_hash, ms = _run(command, args.store, args.app_db, columnar=False)
            off_ms = ms if off_ms is None else min(off_ms, ms)
            if args.cold:
                _purge()
            on_rc, on_hash, ms = _run(command, args.store, args.app_db, columnar=True)
            on_ms = ms if on_ms is None else min(on_ms, ms)
        delta = 100 * (on_ms - off_ms) / off_ms if off_ms else 0.0
        same = off_hash == on_hash and off_rc == on_rc
        note = "SAME" if same else f"DIFF {off_hash}/{on_hash}"
        if same and off_rc != 0:
            # 两侧都非 0 ⇒ 这条命令压根没跑到取数（典型是库被别的进程占着，退 2）。
            # 不算差异，但**必须标出来**，否则"全绿"是假的。
            note += f"（两侧都 rc={off_rc}，这条没真跑到取数）"
        print(f"{name:15s} {off_ms:8d} {on_ms:8d} {delta:7.1f}%  "
              f"{off_rc}/{on_rc}  {note}")
        if not same:
            failures.append(name)
    if failures:
        print(f"\n!! 这些命令两侧输出不同：{failures}")
        return 1
    print("\n全部命令列存开/关逐字节相同。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
