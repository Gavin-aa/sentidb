"""陈旧读数（T-26）：**派生读数**，不是一列。

## 为什么不是"加一列 `last_observed_at`"

实体行里**没有**观测时间列（`observ*` 在 `appdb.py` / `multimodel.py` 零命中），但**数据
是有的**：`versions-by-key.tsv` 记着每个键的每个区间（带 `seq`），`commits.log` 把 `seq`
换成入库时间（`committed_at()`）。所以"多久没被写过"是一次扫描就能算出来的读数，
**加列反而是第二份真值**（那个列只是 `commits.log` 的副本）。

## 为什么叫 `last_write_at`，不叫"最后观测时间"

今天"最后写入"恰好等于"最后抓取"——因为我们只在抓取时写。**将来**加了"重抓但不改内容"
它们就不再相等，而那时才需要**采集侧写入**的观测时间列。名字现在就叫错，下一个人会以为
"重抓了就该更新"，然后去改一个派生读数。

## 分桶

一周 / 一个月 / 一个季度 / 一年——边界写进输出（`# 分桶：30 / 90 / 365 天`），否则
"桶里 12 条"这个数没法解释。`--stale N` 只数"超过 N 天没写"的那些，**必须**等于
对应桶的和（判据里对拍）。
"""
from __future__ import annotations

import time

#: 分桶边界（天）。**改这里就要改输出的 `# 分桶` 那一行**（同一份来源）。
STALE_BUCKETS: tuple[int, ...] = (30, 90, 365)

#: 桶的标签（与 `STALE_BUCKETS` 一一对应，含最后那个"一年以上"）。
BUCKET_LABELS: tuple[str, ...] = ("30 天内", "30–90 天", "90–365 天", "一年以上")


def _decode_sort_key(text: str) -> str:
    """`_sort_key` 的逆（与 `defects._decode_sort_key` 同一算法）。

    索引里 `src_id` 是**保序编码**（整数 `"0031001"`），不decoded 回原文的话，
    "陈旧 1 条"在读数里对、按桶筛却筛出 0 行。
    """
    value = str(text)
    if len(value) > 3 and value[:3].isdigit():
        digits = value[3:]
        if len(digits) == int(value[:3]) and digits.isdigit():
            return str(int(digits))
    return value


def last_write_seqs(store) -> dict[tuple[str, str], int]:
    """`(kind, src_id) → 最后一次写入的 seq`（**全部键**，活行在调用方筛）。

    一次扫 `versions-by-key` 的区间表，不逐键 `history_of`（那会逐条读字节算 digest，
    O(键数 × 版本数)）；代价与 `defects.multi_version` 同一类。
    """
    store._load_versions()                       # 惰性缓存：开库后只载一次
    index = store._versions_by_key or {}
    last: dict[tuple[str, str], int] = {}
    for (kind, key_text), intervals in index.items():
        if not intervals:
            continue
        seq = max(int(interval[0]) for interval in intervals)
        last[(str(kind), _decode_sort_key(key_text))] = seq
    return last


def live_last_write(store, *, now: float | None = None) -> dict:
    """**活行**的 `last_write_at` 读数（分桶 + 可选阈值）。

    返回::

        {"total": 活行里能算出时间的条数,
         "buckets": [{"label", "low_days", "high_days", "count"}, …],
         "missing_time": 有活行但版本账里查不到 seq 的条数,
         "oldest": {"kind", "src_id", "days"} | None,
         "threshold_days": 调用方给的阈值（None = 全部）,
         "threshold_count": 超过阈值的条数}
    """
    moment = time.time() if now is None else float(now)
    last = last_write_seqs(store)
    buckets = [{"label": label,
                "low_days": (STALE_BUCKETS[index - 1] if index else 0),
                "high_days": STALE_BUCKETS[index] if index < len(STALE_BUCKETS) else None,
                "count": 0}
               for index, label in enumerate(BUCKET_LABELS)]
    total = 0
    missing = 0
    oldest = None
    for kind in store.kinds():
        # B-01：**空 kind 一个字节都不碰**。`all_rows(kind)` 会经 `_rows_of(create=...)`
        # 把不存在的段懒建成 0 字节文件——而这是一条只读读数（`defects.py:44-49` 的护栏
        # 就是为这个洞写的，这里原样抄一份）。
        if store.live_rows(kind) <= 0:
            continue
        for key, _row in store.all_rows(kind):
            seq = last.get((str(key.kind), str(key.src_id)))
            if seq is None:
                missing += 1
                continue
            at = store.committed_at(seq)
            if at is None:
                missing += 1
                continue
            days = max(0.0, (moment - float(at)) / 86400.0)
            total += 1
            for item in buckets:
                upper = item["high_days"]
                if upper is None or days <= upper:
                    item["count"] += 1
                    break
            if oldest is None or days > oldest["days"]:
                oldest = {"kind": str(key.kind), "src_id": str(key.src_id),
                          "days": round(days, 1)}
    return {"total": total, "buckets": buckets, "missing_time": missing,
            "oldest": oldest}


def threshold_count(reading: dict, days: int) -> int:
    """超过 `days` 天的条数**从分桶算**（与桶同源 ⇒ 不可能对不上）。"""
    return sum(item["count"] for item in reading["buckets"]
               if item["low_days"] >= int(days))
