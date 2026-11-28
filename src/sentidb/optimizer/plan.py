"""挑计划：在"速度 ↔ 召回"二维平面上做一次可解释的选择。

规则只有一句话：**先按召回目标划一条线，再在达标的那半边里挑估计最快的**。

为什么是"先约束召回、再优化延迟"，而不是"给两个目标加权"：加权需要一个把召回换算成毫秒的
汇率，而那个汇率**没有任何实测依据**（P5 给的是"某个 nprobe 下 recall 与延迟各是多少"，
不是"少一个百分点的召回值多少毫秒"）。定一个召回下限则不需要汇率：它是一句可以直接对用户
复述的承诺——"这次查询的估计召回不低于 0.90"。把目标做成参数而不是常数，是为了让这条线的
位置**可调、可测**（`scripts/experiment_planner.py` 就是拿它做对比实验的）。

**没有达标计划时不报错**：挑估计召回最高的那个（并列取最快的），并在 `notes` 里如实写明
"没有计划达到目标"。拒绝执行才是更坏的选择——用户要的是结果，而"质量没达标"可以连同结果
一起交代。这条在演示里真的会发生：把 `recall_target` 调到 0.99、同时钉住 `--backend ivf
--nprobe 1`，就是"你要的那个计划达不到你要的质量"。
"""

from __future__ import annotations

from dataclasses import dataclass

from sentidb.optimizer import cost


@dataclass(frozen=True)
class Choice:
    """选计划的结果：选中的计划 + 全部候选 + 一句可核对的中文理由。"""

    plan: cost.Plan
    candidates: tuple
    recall_target: float
    reason: str
    notes: tuple                    # 额外要如实说出来的话（强制开关、没达标、曲线来源…）

    def to_dict(self) -> dict:
        """`EXPLAIN` / 查询结果里的形状（JSON 可序列化；候选按"能达标 + 快"排序）。"""
        return {
            "plan": self.plan.to_dict(),
            "reason": self.reason,
            "notes": list(self.notes),
            "recall_target": self.recall_target,
            "candidates": [
                dict(item.to_dict(),
                     eligible=item.recall >= self.recall_target,
                     verdict=_verdict(item, self.plan, self.recall_target))
                for item in self.candidates
            ],
        }


def _verdict(item: cost.Plan, chosen: cost.Plan, target: float) -> str:
    """每个候选计划的一句话说明——`EXPLAIN` 表里的那一列，让理由可以逐行核对。"""
    if item.key() == chosen.key():
        return "选中" + ("（达标里最快）" if item.recall >= target else "（估计召回最高）")
    if item.recall < target:
        return f"召回 {item.recall:.3f} < 目标 {target:.2f}"
    return f"达标但慢 {item.milliseconds - chosen.milliseconds:.2f} ms"


def _validated_target(value) -> float:
    """召回目标必须是 `(0, 1]` 里的数：0 会让"达标"失去意义，>1 则永远没有计划达标。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"recall_target 必须是 (0, 1] 里的数，收到 {value!r}")
    target = float(value)
    if not 0.0 < target <= 1.0:
        raise ValueError(f"recall_target 必须落在 (0, 1]，收到 {value!r}")
    return target


def choose(*, n_live: int, selectivity: float, k: int, oversample: int,
           nlist: int = cost.DEFAULT_NLIST,
           recall_target: float = cost.DEFAULT_RECALL_TARGET,
           backend: str | None = None, filter_mode: str | None = None,
           nprobe: int | None = None, n_index_segments: int = 1,
           n_scanned_segments: int = 0) -> Choice:
    """在候选计划里选一个，并给出"为什么是它"。

    两步，都不需要"召回换毫秒"的汇率：

    1. **达标集合** = 估计召回 ≥ `recall_target` 的那些；在集合内取估计延迟最小的
       （并列取估计召回更高的，再并列按计划名——同一个输入永远给出同一个计划）；
    2. 一个都不达标时，取估计召回最高的（并列取最快的），并在 `notes` 里说明"没有计划
       达到目标"。

    `recall_target` 这里收的是**真正的数**（`None` 的含义"用默认值"由门面层解析掉）：
    两处都接受 None 的话，"没给"与"给错了"就会长成同一句话。

    `n_live` 与 `n_index_segments` 是分段之后模型多出来的两个输入端（决定 7）：
    `n_live` 是"本次**真的**会扫的存活行数"（`Eventual` 下不含 growing 段），
    `n_index_segments` 是"其中会建 IVF 索引的段数"（默认 1 = 单段世界）。
    `n_scanned_segments`（默认 0）是"本次要扫几段"——评审 IVF 定价那一轮加的、收尾轮
    按驻留实验重新标定过（G95）：它给**每个**候选加同样一笔 `SEGMENT_SCAN_MS × 段数`
    **（每查询一次，不乘轮数）**，所以不改相对次序。
    **三者都不改变规则本身**——第一步那条召回线、第二步那个比较，一个字都没动；变的只是
    被比较的那些估计值。这条界线很重要：规则是判据（"命中召回目标再最快"），模型是输入，
    **把估计改准与把判据改松是两件事**。

    **并列的取向在"ivf 塌到 brute"之后变得要紧**（评审那一轮）：一座没有段建 IVF 的库上，
    `post+ivf@k` 的估计值与 `post+brute` 逐位相同，第二步的 `min` 于是落到计划名上
    （`item.key()`，b 在 i 之前 ⇒ 选 `post+brute`）。这不是"顺手加的一条规则"：
    **执行器做的本来就是同一件事**（I1 之后两条后端逐位相同），选 brute 只是让报告里
    的那条计划与实测更快的那条一致（实测 34.4 ms 对 ivf@64 的 61.3 ms）。
    """
    target = _validated_target(recall_target)
    pool = cost.candidates(n_live=n_live, selectivity=selectivity, k=k, oversample=oversample,
                           nlist=nlist, backend=backend, filter_mode=filter_mode,
                           nprobe=nprobe, n_index_segments=n_index_segments,
                           n_scanned_segments=n_scanned_segments)
    eligible = [item for item in pool if item.recall >= target]
    if eligible:
        chosen = min(eligible, key=lambda item: (item.milliseconds, -item.recall, item.key()))
        reason = (f"达标（估计召回 ≥ {target:.2f}）的计划里 {chosen.to_text()} 估计最快"
                  f"（{chosen.milliseconds:.2f} ms，估计召回 {chosen.recall:.3f}）")
    else:
        chosen = min(pool, key=lambda item: (-item.recall, item.milliseconds, item.key()))
        reason = (f"没有任何候选计划达到召回目标 {target:.2f}；"
                  f"选估计召回最高的 {chosen.to_text()}"
                  f"（{chosen.recall:.3f}，估计 {chosen.milliseconds:.2f} ms）")

    notes = []
    short = [item for item in pool if item.recall < target]
    if eligible and short:
        # 把"差一点就被选上的那个"写出来：它是"为什么没选更快的计划"的答案
        best_short = max(short, key=lambda item: (item.recall, -item.milliseconds, item.key()))
        notes.append(
            f"{best_short.to_text()} 的估计召回 {best_short.recall:.3f} 低于目标 {target:.2f}，"
            f"所以没选它（它估计 {best_short.milliseconds:.2f} ms，"
            f"{'更快' if best_short.milliseconds < chosen.milliseconds else '更慢'}）")
    if not eligible:
        notes.append(f"已选的计划本身也没达标（{chosen.recall:.3f} < {target:.2f}）："
                     f"这是当前计划空间里能给出的最高估计召回")
    notes.append(f"召回曲线来源：{cost.curve_note(n_live)}")
    for axis, value in (("backend", backend), ("filter_mode", filter_mode),
                        ("nprobe", nprobe)):
        if value is not None:
            notes.append(f"{axis}={value} 是你指定的（调试开关）：计划空间被限制在这一条上，"
                         f"但选出来的计划仍然走同一套规则")

    ordered = tuple(sorted(pool, key=lambda item: (item.recall < target, item.milliseconds,
                                                   -item.recall, item.key())))
    return Choice(plan=chosen, candidates=ordered, recall_target=target,
                  reason=reason, notes=tuple(notes))
