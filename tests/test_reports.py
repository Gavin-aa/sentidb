"""**生成的报告与它的手写源**必须逐字一致（I3 的回归判据）。

## 这条纪律防的是什么

`docs/reports/p9_segment_experiments.md` 的第 7 ~ 12 节**不是手写的**：`render_report` 把
`docs/reports/p9_notes.md` **整篇原样**插进去（`scripts/experiment_segments.py` 的
`data["notes"]`）。于是有一个很容易踩的坑：**更正写在生成物里、没写回源文件**——
下一次重跑（或 `--from-json` 重渲染）就把那些更正**抹掉**，而且没有任何东西会报错。

I3 就是这个坑的现场：四处"后续 2026-09-27"的标注只存在于报告里，
`p9_notes.md`（源）里没有。修法是**把标注搬回源文件**（那才是唯一出处），
再用同一次测量重渲染报告；这条用例把那件事钉住：**两者一旦漂移就红**
（见计划 **G101**）。

## 为什么它对"重跑"是稳定的

`notes` 是**逐字**嵌进去的，所以无论报告是用哪一轮测量重渲染的，
嵌进去的那一段都应当与源文件相同。红的只可能是两种情况：
①有人直接改了生成物（手改会被下一次重渲染吞掉，等于白改）；
②改了源文件却忘了重渲染（读者看到的还是旧的）。
两种都该红。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P9_NOTES = ROOT / "docs/reports" / "p9_notes.md"
P9_REPORT = ROOT / "docs/reports" / "p9_segment_experiments.md"


def test_the_p9_report_embeds_its_hand_written_notes_verbatim():
    """报告第 7~12 节 == `docs/reports/p9_notes.md`（整篇、逐字）。

    定位方式是"notes 的首行与末行在报告里的位置"——不靠行号常量，
    所以报告前面加一节、或 notes 变长变短都不会让这条用例误报。
    """
    notes = P9_NOTES.read_text(encoding="utf-8")
    report = P9_REPORT.read_text(encoding="utf-8")
    notes_lines = notes.splitlines()
    report_lines = report.splitlines()

    first, last = notes_lines[0], notes_lines[-1]
    assert first in report_lines, f"报告里找不到 notes 的首行：{first!r}"
    assert last in report_lines, f"报告里找不到 notes 的末行：{last!r}"
    start = report_lines.index(first)
    end = len(report_lines) - 1 - report_lines[::-1].index(last)
    assert end >= start, "notes 的末行出现在首行之前——报告被拼坏了"

    embedded = "\n".join(report_lines[start:end + 1])
    assert embedded.strip() == notes.strip(), (
        "报告里嵌的那一段与 `docs/reports/p9_notes.md` 不一致："
        "要么有人直接改了生成物（下一次重渲染会抹掉），"
        "要么改了源文件却忘了重渲染。修法见本文件 docstring。")
