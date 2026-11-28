"""**行合并的唯一口径**（D-97 + 审查发现的「来源降级」）。

## 两条规则，缺一不可

### ① NULL 是「这次没说」，不是「这次说是空」

平台的不同响应携带的字段不同：**列表页**有 `follower_count`、**资料页**没有（投影成 `None`）。
而落盘是整行替换 ⇒ 先被列表页看见的人，在被抓一次资料页之后粉丝数就没了。

实测后果（真库）：32,566 个 `depth=0`（抓过资料页）的用户**全部**没有粉丝数，
93,275 个 `depth=1`（只在列表里出现）的用户**全部**有值 —— 方向与"抓得越全数据越好"完全相反。

⇒ 新值是 `None` 且旧值非 `None` 时，**保留旧值**。要表达"清空"就写空串 `""`（二者在库里本来就可区分）。

### ② 来源单调：更弱的观测不许降级更强的行

⚠️ 光有①挡不住这一条 —— 降级的那个值**不是 None**（`depth` 被 `1` 覆盖、`detail_state` 被 `list` 覆盖）。
实测：`_scratch/p02/mm_full` 里有 **245 行**「抓过资料页、行却是 `depth=1`/`list`」。
集合对拍精确相等：dbgraw 里"只在列表、没有资料页" ∩ 全量语料有资料页 = 245，
库里 `depth != 0` 却有资料页的也正好 245（pred-only 0 / actual-only 0）。

⇒ `depth` 只允许**变小**（0 最强：抓过资料页）；`detail_state` 只允许**升**（`full` > `list`）。

## 为什么放在一个函数里

`relational/loader.py`（多行合并）与 `corpus.py`（单实体增量）两处都要用它。
两处各写一份合并逻辑，迟早有一处忘掉第二条规则 —— 而这个 bug 的形态正是"一处改了、另一处没改"。
"""

from __future__ import annotations

from typing import Any, Mapping

#: 用户行的三个来源（`depth`）：详情页 0 < 列表投影 1 < 正文里捎带出来的 2。
#:
#: **这个顺序只有这一处定义**：数字越小越强，所以规则②对 `depth` 就是"只允许变小"。
#: 装载器（`relational/loader.py`）从这里 import（`loader.DEPTH_FULL` 仍然是同一个值），
#: 两处各写一遍 `0, 1, 2` 的后果是"某一侧把顺序理解反了"时**不会有任何东西报错**
#: ——而它的表现恰好是"某一次装载把强行降级"，也就是这个 bug 本身。
DEPTH_FULL, DEPTH_LIST, DEPTH_BODY = 0, 1, 2

#: `detail_state` 的强弱次序：数字越大越强（越大越不该被小值覆盖）。
DETAIL_RANK: dict[str, int] = {"list": 1, "full": 2}


def _keep_old(old: Any, new: Any) -> bool:
    """这一列该保留旧值吗（规则①）。"""
    return new is None and old is not None


def _source_is_weaker(old: Any, new: Any, column: str) -> bool:
    """新观测在这一列上比旧行**更弱**吗（规则②）。"""
    if column == "depth":
        # `0` = 抓过资料页（最强）；数字越大越弱。旧行更强 ⇒ 不许降级。
        try:
            return int(new) > int(old)
        except (TypeError, ValueError):
            return False
    if column == "detail_state":
        old_rank = DETAIL_RANK.get(str(old), 0)
        new_rank = DETAIL_RANK.get(str(new), 0)
        return new_rank < old_rank
    return False


def merge_rows(existing: Mapping[str, Any] | None,
               incoming: Mapping[str, Any]) -> dict[str, Any]:
    """把一次观测叠到已有行上，返回合并后的整行（不改任何入参）。

    `existing=None`（这一类还没有这一行）⇒ 原样返回 `incoming` 的浅拷贝：
    第一次观测就是它本身，没有"保留旧值"可言。

    列集合取**两者并集**：旧行有、这次没有的列原样留着（"这次没说"）；这次有、旧行没有的列照收。
    `src_id` 这类身份列不在"保护"范围内——它们两次必须相同（不同的话那不是同一行）。
    """
    if existing is None:
        return dict(incoming)

    merged: dict[str, Any] = dict(existing)
    for column, new in incoming.items():
        if column not in existing:
            merged[column] = new
            continue
        old = existing[column]
        if _source_is_weaker(old, new, column):
            continue                       # 规则②：更弱的观测不降级
        if _keep_old(old, new):
            continue                       # 规则①：NULL 不覆盖已知值
        merged[column] = new               # 正路：新值有效，覆盖
    return merged
