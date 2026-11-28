"""计划选择：规则是否成立、理由里的数字是否来自模型、以及各种边界是否说清楚了。

"为什么这么选"是本层的**交付物之一**（spec §5.2："`EXPLAIN` 能说出'为什么选它'，
且理由可被数据验证"）。所以这里除了断言选中的计划，还要断言理由里出现的数字与模型算出来的
一致——理由要是模板里写死的，这些用例会红。
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from sentidb.optimizer import cost, plan

# 一个"千条级、真实规模"的库：模型在这一档上的取舍最接近演示场景
N_LIVE = 1_460
K = 10
OVERSAMPLE = 4


def test_choose_prefers_the_fastest_eligible_plan():
    """没有任何过滤条件时选 post+brute：它估计最快，而且估计召回是 1.0。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)

    assert choice.plan.key() == ("brute", "post", None, None)
    assert choice.plan.recall == 1.0
    assert choice.recall_target == cost.DEFAULT_RECALL_TARGET
    assert "post+brute" in choice.reason and "估计最快" in choice.reason


def test_choose_drops_a_fast_plan_that_misses_the_recall_target():
    """选择性高的谓词：post 的候选预算不够，**宁可慢也要不漏**——选 pre+brute。

    这一档里 pre 连延迟都更省（掩码的钱 < 四轮全量扫描），所以两条判据同向；
    真正的"为了召回牺牲速度"在 IVF 那一侧（见下一个用例）。
    """
    choice = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)

    assert choice.plan.key() == ("brute", "pre", None, None)
    assert choice.plan.recall == 1.0
    # `notes` 点名的是**召回最接近目标**的那一条计划：1 万曲线下 `nprobe=64` 的 0.876，
    # 而且它比选中的 `pre+brute`（5.688 ms）**更慢**（重标定后是 6.30 ms——`pre+ivf` 多付了
    # 一次全库顺序读与 pre 内核的钱，见 p8 报告 §9）——这正是"为了召回牺牲速度"的证据。
    # 计划原文这里写的是 `post+brute` 的 0.640：那是**后过滤**一侧的数，不是"差一点就被选上"
    # 的那一条（`cost._rounds` 把 post 的轮数顶到上限、召回仍只有 0.64），见"实施中发现的问题" F11。
    assert any("pre+ivf(nlist=256, nprobe=64)" in note and "0.876" in note
               for note in choice.notes), choice.notes
    assert any("更慢" in note for note in choice.notes), choice.notes
    # post+brute 的 0.640 依然是被否掉的那个数，只是它出现在候选表/模型里（这条断言把它补回来）
    post_brute = [item for item in choice.candidates
                  if item.key() == ("brute", "post", None, None)][0]
    assert post_brute.recall == pytest.approx(0.640)
    assert post_brute.recall < choice.recall_target
    assert post_brute.milliseconds > choice.plan.milliseconds       # 它也更慢，两条判据同向


def test_choose_takes_the_approximate_index_when_it_is_good_enough():
    """十万级库：IVF 的 `nprobe=16` 在 P5 里就有 0.905 的召回，目标线放它过关——就该用它。

    **这才是"二维代价"的意义**：关系库里没有"用索引会算错"这回事；这里用近似索引要过一个
    召回下限，过了就该用，而它比暴力快一个数量级（模型：12.26 ms 对 110.77 ms）。
    """
    choice = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE)

    assert choice.plan.backend == "ivf"
    assert choice.plan.nprobe == 16
    assert choice.plan.recall >= choice.recall_target
    brute = [item for item in choice.candidates
             if item.backend == "brute" and item.filter_mode == "post"][0]
    assert choice.plan.milliseconds < brute.milliseconds


def test_a_tighter_recall_target_pushes_the_choice_back_to_the_exact_plan():
    """同一个库、同一个查询，只把召回目标从 0.90 提到 0.99：改选暴力（精确）。

    十万级的 P5 曲线在 `nprobe=64` 时召回 0.970——过得了 0.90，过不了 0.99；
    而唯一能到 1.0 的 IVF 配置是全扫（比暴力还慢）。所以目标线一动，选择就翻。
    """
    loose = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                        recall_target=0.90)
    strict = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         recall_target=0.99)

    assert loose.plan.backend == "ivf"
    assert strict.plan.backend == "brute"
    assert any("低于目标" in note for note in strict.notes)


def test_the_reason_names_the_numbers_it_used():
    """理由里的数字必须来自模型本身（不是模板里写死的）。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=0.4, k=K, oversample=OVERSAMPLE)

    assert f"{choice.plan.milliseconds:.2f} ms" in choice.reason
    assert f"{choice.plan.recall:.3f}" in choice.reason
    assert f"{choice.recall_target:.2f}" in choice.reason


def test_choose_falls_back_to_the_highest_recall_when_nothing_is_eligible():
    """没有计划达标时**不报错**：取估计召回最高的那个，并如实说明它也没达标。"""
    choice = plan.choose(n_live=10_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         backend="ivf", nprobe=1, recall_target=0.9)

    assert choice.plan.recall == pytest.approx(0.226)
    assert choice.plan.recall < choice.recall_target
    assert "没有任何候选计划达到召回目标" in choice.reason
    assert any("也没达标" in note for note in choice.notes)


def test_pinned_axes_restrict_the_plan_space_and_are_reported():
    """调试开关限制的是**计划空间**，不是"绕过优化器"：选出来的仍走同一套规则，且被说明。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE,
                         filter_mode="post")

    assert choice.plan.filter_mode == "post"
    assert all(item.filter_mode == "post" for item in choice.candidates)
    assert any("filter_mode=post 是你指定的" in note for note in choice.notes)


def test_choose_is_deterministic_and_handles_the_empty_library():
    """同一个输入永远给同一个计划；空库退化成 post+brute（改造前的默认值）。"""
    first = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)
    second = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)
    assert first.plan.key() == second.plan.key()
    assert first.reason == second.reason
    assert [item.key() for item in first.candidates] == \
           [item.key() for item in second.candidates]

    empty = plan.choose(n_live=0, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert empty.plan.key() == ("brute", "post", None, None)
    assert empty.plan.milliseconds == 0.0


def test_recall_target_is_validated():
    for bad in (0.0, -0.1, 1.1, None, True, "0.9"):
        with pytest.raises(ValueError, match="recall_target"):
            plan.choose(n_live=10, selectivity=1.0, k=1, oversample=4, recall_target=bad)


# ---- 超出计划原文的补充（教训 3：**没有调用点**的代码要直接测；教训 B：写完全断言先做变异）----
#
# Task 6 有两块交付物在本 Task 结束时**一个调用点都没有**，而计划原文那 9 条一个字都没提到
# （先给结论：把 `_verdict` 整个方法体换成 `return ""`、把 `to_dict` 里的 `eligible` 写死成
# `True`、或者把 `ordered` 直接改成 `tuple(pool)`，原文那 9 条**一条都不红**）：
#
# * `Choice.to_dict()` 与它唯一的使用者 `_verdict()`——`EXPLAIN` 的全部形状，第一个调用方是
#   Task 7 的 `SentiDB.explain()`。这里逐字钉住"候选表怎么排序、每条判词怎么写"，
#   因为 EXPLAIN 的输出就是这些东西；
# * `choose` 的 `nlist` 形参：原文没有一条用例传过它，而 `db` 会拿用户的 `--nlist` 喂进来
#   （Task 8/11/13）。
#
# 另外三类是"原文测了、但换个假的照样绿"的位置：
#
# * `notes` 里的**曲线来源**与三个调试开关的说明（原文只测了 `filter_mode` 这一个轴）；
# * `reason` 的**具体性**：原文只断言了"数字在里面"，没有断言"两个不同的选择给出两句不同的理由"
#   ——后者才是"不是一句模板"的直接证据；
# * `choose` 是不是**真的经由 `cost.estimate`** 做决定。spec §8 风险 3 的变异用例在 Task 7
#   （它 `monkeypatch.setattr(cost, "estimate", fake)`），这里先把"这个接口允许换模型"钉住：
#   换掉之后选择必须跟着变，换回来必须变回去（顺带证明 `choose` 没有在模块级缓存计划空间）。
#
# 最后两条是**决定 4 的边界**：没有统计信息（选择率按 1.0）时选出来的确实是 `post+brute`，
# 但只在 `k ≤ n_live ≤ 1 万` 这一档上——两个方向各自的边界见"实施中发现的问题" F12。


def test_choice_to_dict_is_the_explain_shape_and_is_json_serializable():
    """`to_dict()` 是 `EXPLAIN` / 查询结果要吐出去的形状：键集固定、JSON 可序列化、候选表有序。

    十万级、不加谓词这一档（`n_live=100_000`、`k=10`、`oversample=4`）有 8 条达标计划，
    **全场最快的那条（`post+ivf(nprobe=1)`，1.77 ms）排在达标块之后**——这正是"二维平面"的意义：
    候选表的排序键是"先能达标、再比快"，不是单纯的延迟排行榜。
    """
    choice = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    payload = choice.to_dict()

    assert set(payload) == {"plan", "reason", "notes", "recall_target", "candidates"}
    assert payload["plan"] == choice.plan.to_dict()
    assert payload["reason"] == choice.reason
    assert payload["notes"] == list(choice.notes)
    assert payload["recall_target"] == cost.DEFAULT_RECALL_TARGET == choice.recall_target == 0.90

    candidates = payload["candidates"]
    assert len(candidates) == 12                          # 2 个暴力 + 2 × 5 个 IVF
    assert sum(1 for item in candidates if item["eligible"]) == 8
    for item in candidates:
        assert set(item) == set(choice.plan.to_dict()) | {"eligible", "verdict"}
        assert item["eligible"] is (item["estimated_recall"] >= 0.90)

    texts = [item["text"] for item in candidates]
    assert texts[:3] == ["post+ivf(nlist=256, nprobe=16)",      # 12.256 ms / 0.905，选中
                         "post+ivf(nlist=256, nprobe=64)",      # 45.818 ms / 0.970
                         "post+brute"]                          # 110.768 ms / 1.000
    # 重标定把 `pre+ivf(nprobe=16)` 从第 2 位挤到第 5 位（26.49 → 204.99 ms）：它现在要付
    # 全库顺序读（1.36e-3×100000 = 136 ms）与 pre 内核（6.80e-3×6250 = 42.5 ms）两笔，
    # 见 p8 报告 §9 与 `cost.PRE_SCAN_MS_PER_DOC` / `cost.PRE_MS_PER_VEC` 的注释。
    assert texts[4] == "pre+ivf(nlist=256, nprobe=16)"          # 204.988 ms / 0.905
    assert texts[8] == "post+ivf(nlist=256, nprobe=1)"          # 1.77 ms / 0.745：最快，但不达标
    assert [item["eligible"] for item in candidates] == [True] * 8 + [False] * 4

    verdicts = {item["text"]: item["verdict"] for item in candidates}
    assert verdicts["post+ivf(nlist=256, nprobe=16)"] == "选中（达标里最快）"
    assert verdicts["post+ivf(nlist=256, nprobe=64)"] == "达标但慢 33.56 ms"   # 45.818 − 12.256
    assert verdicts["post+ivf(nlist=256, nprobe=1)"] == "召回 0.745 < 目标 0.90"
    json.dumps(payload)     # numpy 标量、集合这类东西不能在 EXPLAIN 的返回值里


def test_choice_to_dict_says_so_when_nothing_is_eligible():
    """一个都不达标时判词的措辞换成"估计召回最高"——**不是**"达标里最快"。

    判别式：把 `_verdict` 里那个分支删掉（永远返回"（达标里最快）"），这条立刻红。
    """
    choice = plan.choose(n_live=10_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         backend="ivf", nprobe=1, recall_target=0.9)
    payload = choice.to_dict()

    assert payload["plan"]["text"] == "post+ivf(nlist=256, nprobe=1)"
    assert payload["candidates"][0]["verdict"] == "选中（估计召回最高）"
    assert all(item["eligible"] is False for item in payload["candidates"])
    json.dumps(payload)


def test_the_pinned_axes_all_show_up_in_the_notes_and_nlist_reaches_the_plan_space():
    """三个调试开关**每一个**都要在 `notes` 里留下名字，`nlist` 要真的进计划空间。

    这条计划挑的是 `nlist=32, nprobe=4`：`4/32 = 0.125` 落在实测点 `16/256` 与 `64/256` 之间，
    插值给出的召回正好是两者的中点 `(0.618 + 0.876)/2 = 0.747` < 0.90——于是没有计划达标，
    走"估计召回最高"那条路（F9 记过：钉住的 off-grid 比例走的是公开的插值）。
    """
    choice = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE,
                         backend="ivf", filter_mode="pre", nprobe=4, nlist=32)

    assert len(choice.candidates) == 1
    assert choice.plan.key() == ("ivf", "pre", 32, 4)       # nlist 在 key 里，是计划身份的一半
    assert choice.plan.recall == pytest.approx((0.618 + 0.876) / 2) == pytest.approx(0.747)
    for axis in ("backend=ivf 是你指定的", "filter_mode=pre 是你指定的", "nprobe=4 是你指定的"):
        assert any(axis in note for note in choice.notes), choice.notes
    assert any("已选的计划本身也没达标（0.747 < 0.90）" in note for note in choice.notes)
    curve_note = f"召回曲线来源：{cost.curve_note(N_LIVE)}"
    assert curve_note in choice.notes
    # 曲线来源这一行必须**逐字**是 `cost.curve_note` 的说法（"这次用的哪条实测曲线"要能核对）
    assert curve_note == "召回曲线来源：P5 实测 1 万/簇状（低于最小实测规模，是**外推**）"


def test_choose_reads_the_cost_model_at_call_time_so_the_model_can_be_swapped(monkeypatch):
    """选择必须**经由 `cost.estimate`** 做出来，而不是照着一张写死的表念。

    这就是 Task 7 那条变异用例（`test_the_choice_follows_the_cost_model_not_a_hardcoded_table`）
    的机制：它 `monkeypatch.setattr(cost, "estimate", fake)`。这里先在小范围证明**这个接口允许
    换模型**——换成"IVF 永远最便宜"之后选择跟着变成 IVF，换回来又变回 `post+brute`
    （第三段顺带证明 `choose` 没有在模块级或函数级缓存计划空间）。
    """
    real = cost.estimate
    before = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert before.plan.key() == ("brute", "post", None, None)
    assert before.plan.milliseconds == pytest.approx(2.374 + cost.QUERY_FIXED_MS)                 # 1.10e-3×1460 + 0.768

    def fake(**kwargs):
        item = real(**kwargs)
        if item.backend == "ivf":
            return dataclasses.replace(item, milliseconds=0.001, recall=1.0)
        return dataclasses.replace(item, milliseconds=999.0)

    monkeypatch.setattr(cost, "estimate", fake)
    swapped = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert swapped.plan.backend == "ivf"
    assert swapped.plan.key() == ("ivf", "post", 256, 1)                    # 并列里最快的那条
    assert swapped.plan.milliseconds == 0.001
    # 理由跟着换了主语：说"最快"的是 IVF 那条，一个"brute"字都不该再出现
    assert "post+ivf(nlist=256, nprobe=1)" in swapped.reason
    assert "brute" not in swapped.reason

    monkeypatch.undo()
    again = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert again.plan.key() == before.plan.key() and again.reason == before.reason


def test_the_reason_is_specific_to_the_choice():
    """四个不同的选择要给出四句**不同**的理由，每句都点着自己那条计划的名字与毫秒数。

    判别式：把 `reason` 换成一句常量（如 "已选择最优计划"），这条立刻红——而原文那 9 条里
    只有一条碰了 `reason`（且只查"数字在不在里面"），换一句**带别的计划名字**的模板
    （如写死 "post+brute"）照样绿。
    """
    loose = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    tight = plan.choose(n_live=N_LIVE, selectivity=0.02, k=K, oversample=OVERSAMPLE)
    indexed = plan.choose(n_live=100_000, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    hopeless = plan.choose(n_live=10_000, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                           backend="ivf", nprobe=1, recall_target=0.9)

    reasons = {item.reason for item in (loose, tight, indexed, hopeless)}
    assert len(reasons) == 4
    for choice in (loose, tight, indexed, hopeless):
        assert choice.plan.to_text() in choice.reason
        assert f"{choice.plan.milliseconds:.2f} ms" in choice.reason
    assert loose.reason.startswith("达标（估计召回 ≥ 0.90）的计划里 post+brute 估计最快")
    assert hopeless.reason.startswith("没有任何候选计划达到召回目标 0.90；")


def test_a_choice_is_an_immutable_value():
    """`Choice` 是值对象：选完就不许改（与 `cost.Plan` 同一个理由——选了之后被谁改一笔，
    理由里的数字与计划就对不上了）。"""
    choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE)

    assert isinstance(choice.candidates, tuple) and isinstance(choice.notes, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        choice.plan = choice.candidates[1]
    with pytest.raises(dataclasses.FrozenInstanceError):
        choice.reason = "换个说法"


def test_the_degradation_choice_is_the_old_default_all_the_way_across_the_demo_scale():
    """决定 4：**没有统计信息**（选择率按 1.0 估计）时选出来的就是改造前的默认值 `post+brute`。

    这条是端到端的：选择率 1.0、（`k=10`、`oversample=4` 下）`n_live` 从 10 到 1 万逐档都要
    落在 `post+brute` 上，而且理由说的是"估计最快"（不是"没达标的退路"）。旧脚本因此不受影响。
    """
    for n_live in (10, 11, 200, N_LIVE, 5_000, 10_000):
        choice = plan.choose(n_live=n_live, selectivity=1.0, k=K, oversample=OVERSAMPLE)
        assert choice.plan.key() == ("brute", "post", None, None), (n_live, choice.plan.key())
        assert choice.plan.recall == 1.0
        assert "估计最快" in choice.reason


def test_the_degradation_path_is_scale_scoped_at_both_ends():
    """决定 4 那句"`post+brute` **必然**胜出"只在 `k ≤ n_live ≤ 1 万` 这一档成立（F12）。

    两头各一条边界，都是手算得出的：

    * `n_live < k`：候选池比 k 还小，post 的召回上限是 `min(1, n_live/k)`，**达不到**目标线；
      而 `pre+brute` 的召回是 1.0——它贵得多（`n_live=5` 时 0.0528 对 0.0175 ms，重标定后
      `pre` 还要付全库顺序读与 pre 内核），但"达标"那半边先筛人，于是选的是 `pre`，**不是 post**。
    * `n_live=10_001`：`cost.curve_for` 向上取整到"不低于它的最小实测规模"，10 001 条库用的是
      **5 万**那一行（不是 1 万），`nprobe=64` 的实测召回 0.976 因此过了 0.90 线，
      而它只要 5.54 ms——`post+brute`（11.77 ms）被换掉。10 000 那一档还是一样用 1 万这一行，
      最大召回是 `nprobe=64` 的 0.876 < 0.90，所以边界正好落在 10 000 与 10 001 之间。

    **下界在重标定后从 `n_live=9` 挪到了 `n_live<k`**（F24）：原先两个计划的延迟在 `n_live=9`
    上**逐位相同**（都按 `2.4e-3×9 + 1.1e-3×9` 算），于是并列裁决的第二级（召回更高）把 `pre`
    顶上来；现在 `pre` 多两笔钱（9 条上是 0.0950 对 0.0315 ms），并列消失了，`n_live=9` 归 post
    （它的召回 0.90 **恰好**压在目标上，够得着）。所以这条用例改成钉**召回**那一条边界：
    `n_live=5` 时 post 的召回只有 0.50 < 0.90，`pre` 靠 1.0 胜出——判据仍然是"先召回、后延迟"。
    """
    tiny = plan.choose(n_live=5, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert tiny.plan.key() == ("brute", "pre", None, None)
    post_brute = cost.estimate(backend="brute", filter_mode="post", n_live=5, selectivity=1.0,
                               k=K, oversample=OVERSAMPLE)
    assert post_brute.recall == pytest.approx(0.50)             # 池子 5 条 / k=10
    assert post_brute.milliseconds < tiny.plan.milliseconds     # 便宜的没达标，贵的那条赢了
    # 再往上一档（`n_live=9`）边界就收回来了：post 的召回 0.90 恰好够，于是它靠延迟赢
    edge_low = plan.choose(n_live=9, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert edge_low.plan.key() == ("brute", "post", None, None)
    assert cost.estimate(backend="brute", filter_mode="post", n_live=9, selectivity=1.0,
                         k=K, oversample=OVERSAMPLE).recall == pytest.approx(0.90)

    edge = plan.choose(n_live=10_000, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    beyond = plan.choose(n_live=10_001, selectivity=1.0, k=K, oversample=OVERSAMPLE)
    assert edge.plan.key() == ("brute", "post", None, None)
    assert beyond.plan.key() == ("ivf", "post", 256, 64)
    assert beyond.plan.recall == pytest.approx(0.976)
    assert cost.curve_note(10_000) == "P5 实测 1 万/簇状"
    assert cost.curve_note(10_001) == "P5 实测 5 万/簇状"               # 向上取整，且不算外推
    assert f"召回曲线来源：{cost.curve_note(10_001)}" in beyond.notes


def test_a_target_of_one_admits_only_the_exact_plans():
    """召回目标可以取到上界 1.0：那时只有估计召回为 1.0 的四条计划达标，选最便宜的那条。

    这是 `(0, 1]` 这个区间的**上端点**：目标的合法边界与"计划空间里最高召回的那几条"正好重合。
    """
    choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         recall_target=1)

    assert choice.recall_target == 1.0                      # int 归一成 float，仍是真实的值
    # 类型也是这条契约的一部分：`recall_target` 会进 `to_dict()`（JSON 消费者）与理由的格式化，
    # 一会儿是 int 一会儿是 float 会让"公开形状"随调用方的入参漂移。这条断言是补出来的——
    # 删掉 `_validated_target` 里那句 `float(value)`，本文件其余 17 条实测红 **0** 条
    # （比较与格式化都看不出 int/float 的区别），所以它是那个变异唯一的接住者。
    assert isinstance(choice.recall_target, float)
    eligible = [item for item in choice.candidates if item.recall >= choice.recall_target]
    assert [item.key() for item in eligible] == [("brute", "post", None, None),
                                                 ("ivf", "post", 256, 256),
                                                 ("brute", "pre", None, None),
                                                 ("ivf", "pre", 256, 256)]
    assert choice.plan.key() == ("brute", "post", None, None)
    assert choice.plan.milliseconds == pytest.approx(2.374 + cost.QUERY_FIXED_MS)


# ===========================================================================
# 线 3（分段）：段数进模型，但**计划空间一个候选都不多**（决定 7）
# ===========================================================================


def test_choose_passes_the_segment_count_through_to_the_model():
    """`choose` 把段数**透传**给模型：段数一多 `ivf` 的估计就变贵（每段各付一次固定开销），
    而 `brute` 一分钱不变、**计划空间一个候选都不多**。

    这条是"透传"这件事唯一有判别力的写法：断言两个现场（段数 1 与 8）的**逐候选差**，
    而不是笼统地说"估计变大了"——后者在"参数被忽略"时也可能侥幸成立。
    `N_LIVE` 那三条既有用例全都不带这个参数（默认 1），所以它们描述的仍是"只有一段"的世界。
    """
    def _estimates(n_index_segments):
        choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                             recall_target=0.90, n_index_segments=n_index_segments)
        return {item.key(): item.milliseconds for item in choice.candidates}

    few = _estimates(1)
    many = _estimates(8)

    assert set(few) == set(many)          # 计划空间不变（没有"扫几段"这条新维度）
    assert len(few) == 12                 # 两维 × (1 个暴力 + 5 个 nprobe)
    for key, milliseconds in few.items():
        if key[0] == "ivf":
            assert many[key] - milliseconds == pytest.approx(7 * cost.IVF_FIXED_MS), key
        else:
            assert many[key] == milliseconds, key       # 暴力扫描不受段数影响
    # 默认值就是 1：不传这个形参的调用者与显式传 1 的逐候选相同（既有调用者不受影响）
    default = {item.key(): item.milliseconds
               for item in plan.choose(n_live=N_LIVE, selectivity=1.0, k=K,
                                       oversample=OVERSAMPLE, recall_target=0.90).candidates}
    assert default == few


# ===========================================================================
# 两步规则的两个**取向**（本轮变异测量逼出来的 P07 / P08）
# ===========================================================================
#
# `scripts/mutation_pricing_abl.py` 的 P07 / P08 两条变异体（把第一步的并列取向反过来、
# 把第二步改成"只看延迟"）**全量 1377 条一条都没红**——不是"等价变异"，是真缺口：
#
# * 既有那条 `test_choose_falls_back_to_the_highest_recall_when_nothing_is_eligible`
#   把 `backend="ivf", nprobe=1` 钉死了，计划空间里**只剩一个候选**——对一个元素的集合取
#   `min`，比较函数怎么写都一样；
# * 唯一"多候选 + 同估计延迟"的现场（`..._so_the_model_can_be_swapped`）里被换掉的模型让
#   所有 ivf 候选**召回也相同**，于是并列落到 `item.key()` 上，`-item.recall` 那一项没被走到。
#
# 两条都**不断言新行为**，只是把 `plan.choose` docstring 里已经写着的那条规则（"达标里取
# 最快的，并列取召回更高的；一个都不达标时取召回最高的"）变成可判定的。


def test_the_fallback_takes_the_highest_recall_not_the_fastest(monkeypatch):
    """没有计划达标时，"取估计召回最高的那个"是**主判据**——哪怕它不是最快的。

    现场是构造出来的（换掉 `cost.estimate`）：`brute` 最快（1.0 ms）但召回 0.10，
    `ivf` 慢得多（900+ ms）而召回随 `nprobe` 走、最高的那一格（`nprobe=256`，计划空间里
    只有 1/4/16/64/256）是 0.50——两者都低于目标 0.9，所以规则必须先比召回。
    **把第二步写成"只看延迟"（P08）就会选到 brute 那个 1.0 ms 的**。
    """
    real = cost.estimate

    def fake(**kwargs):
        item = real(**kwargs)
        if item.backend == "brute":
            return dataclasses.replace(item, milliseconds=1.0, recall=0.10)
        return dataclasses.replace(item, milliseconds=900.0 + item.nprobe,
                                   recall=min(0.5, item.nprobe / 256))

    monkeypatch.setattr(cost, "estimate", fake)
    choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         recall_target=0.90)

    assert choice.plan.recall == pytest.approx(0.5)
    assert choice.plan.backend == "ivf" and choice.plan.nprobe == 256
    assert choice.plan.milliseconds > 900, "它按定义**不是**最快的那一个"
    assert all(item.recall < choice.recall_target for item in choice.candidates)
    assert "没有任何候选计划达到召回目标" in choice.reason


def test_a_tie_in_latency_is_broken_by_the_higher_recall(monkeypatch):
    """两个都达标、估计延迟**恰好相同**时，取估计召回更高的那个（而不是随便一个/更低的）。

    换掉 `cost.estimate` 让 `brute` 与所有 `ivf` 候选的估计延迟都是 5.0 ms，而 `ivf` 的
    召回是 0.95、`brute` 是 1.00。把第一步的并列项从 `-item.recall` 改成 `item.recall`
    （P07）会选到召回更低的 `ivf`。
    """
    real = cost.estimate

    def fake(**kwargs):
        item = real(**kwargs)
        if item.backend == "brute":
            return dataclasses.replace(item, milliseconds=5.0, recall=1.0)
        return dataclasses.replace(item, milliseconds=5.0, recall=0.95)

    monkeypatch.setattr(cost, "estimate", fake)
    choice = plan.choose(n_live=N_LIVE, selectivity=1.0, k=K, oversample=OVERSAMPLE,
                         recall_target=0.90)

    assert choice.plan.backend == "brute"
    assert choice.plan.recall == 1.0
    assert choice.plan.milliseconds == 5.0
    # 并列里确实有估计召回更低的候选，否则这条什么都没验到
    assert any(item.milliseconds == 5.0 and item.recall < 1.0 for item in choice.candidates)
