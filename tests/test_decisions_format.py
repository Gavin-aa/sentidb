"""`DECISIONS.md` 的**表格形状 + 登记完整性**守卫。

## 形状（为什么会踩）

一行 `| **D-45** | … |` 如果与上一行之间隔了**空行**，它就不是表行而是**段落**——渲染成
`<p>| **D-45** | …</p>`。而"数格数"查不出来：那一行仍然是 6 格、没有异常。markdown
表格块的定义是**连续**以 `|` 开头的行，所以判据必须按"块"来看，不能按行看。
① 每个 `D-*` 行的**上下都必须是 `|` 行**（在块内）；② 块内每行格数一致；
③ 主表（`**D-xx**` 粗体行）6 格、分级表（`D-xx` 行）3 格。

## 登记完整性（D-53 掉出主表之后补的通用判据）

**每个 `D-\\d+` 都要在主表里恰好一行、且在分级表里有分级**。原先只钉 `D-45` / `D-48`，
而"某条掉出主表"已经出过事（T-b 落表格外、T-e 插入时把 D-53 挤掉）——只钉两条等于
"以后新增的、被挤掉的都不管"。

## 跨文档引用（"D-46 从未登记"之后补的）

`DECISIONS` 内部一致还保证不了"**文档引用的编号真的存在**"：计划引用了 `D-46`，而
`DECISIONS` 里 45→47 直接跳号。所以再扫一遍 `docs/` 与 `src/` 的 `D-\\d\\d+`，
每个都必须在主表里（或明确标成"预留"）。只认两位及以上的编号——spec-1 §2.2 的
`D-1` / `D-2` / `D-3` 是那篇 spec 自己的三条裁定，与 `DECISIONS` 的命名是两套。
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DECISIONS = REPO / "DECISIONS.md"
#: 跨文档判据扫哪些根（"红法"探针把它换成临时目录，就不必动真实文档）。
REFERENCE_ROOTS = (REPO / "docs", REPO / "src")
D_ROW = re.compile(r"^\|\s*(?:\*\*)?D-\d+")
MAIN_ROW = re.compile(r"^\|\s*\*\*D-\d+")


def _cells(line: str) -> list[str]:
    body = line.strip()
    return re.split(r"(?<!\\)\|", body[1:-1])


def _blocks(lines: list[str]) -> list[list[tuple[int, str]]]:
    """markdown 表格块 = **连续**以 `|` 开头的行；空行/其它行都切断块。"""
    blocks: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        if line.startswith("|"):
            current.append((index, line))
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def test_every_decision_row_sits_inside_a_markdown_table():
    lines = DECISIONS.read_text("utf-8").splitlines()
    blocks = _blocks(lines)
    inside = {index for block in blocks for index, _ in block}

    rows = [index for index, line in enumerate(lines) if D_ROW.match(line)]
    assert len(rows) >= 56, f"只扫到 {len(rows)} 个 D- 行，路径大概不对"

    orphans = [index + 1 for index in rows if index not in inside]
    assert orphans == [], (
        "这些 D- 行不在任何表格块里（行号）——它们和上/下一行之间有空行，"
        f"会被渲染成段落：{orphans}")

    # 光"在某个 `|` 块里"不够：孤零零一行也是块。真表格必须**以表头开关 + 分隔行**起头，
    # 否则 D-45 上下各一个空行时，它会自成一块而"看起来在表里"。
    for block in blocks:
        head_index, head = block[0]
        assert not D_ROW.match(head), (
            f"第 {head_index + 1} 行是 D- 行，但它所在的块没有表头——"
            f"上面大概率多了一个空行：{head[:60]}")
        assert len(block) >= 3, (
            f"第 {head_index + 1} 行起的表格块只有 {len(block)} 行（表头/分隔/数据）")
        separator = _cells(block[1][1])
        assert separator and all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator), (
            f"第 {block[1][0] + 1} 行不是表格分隔行：{block[1][1][:60]}")
        widths = {len(_cells(line)) for _, line in block}
        assert len(widths) == 1, (
            f"表格块列数不一致（块首行 {head_index + 1}）：{sorted(widths)}")

    for index in rows:
        block = next(b for b in blocks if b[0][0] <= index <= b[-1][0])
        width = len(_cells(block[0][1]))
        expected = 6 if MAIN_ROW.match(lines[index]) else 3
        assert width == expected, (
            f"第 {index + 1} 行的表格块是 {width} 格，应为 {expected} 格："
            f"{lines[index][:40]}…")


def test_every_decision_is_registered_exactly_once_in_both_tables():
    """**每一个** `D-\\d+` 都必须在**主表**里出现**恰好一次**、且**在分级表里至少出现一次**。

    这条取代了原来只盯 `D-45` / `D-48` 的那一条：那版的盲区是真出过事的——
    T-b 让 D-45/D-48 落在表格**外面**（数格数查不出来）、T-e 上一轮**插入 D-54/D-55 时
    把 D-53 的主表行挤掉**（只剩分级表那一行，主表读的人看不到这条裁定）。只钉两条，
    等于"以后新增的、被挤掉的都不管"。

    判据（每条都能红）：
    * 删掉主表里任意一条 `D-xx` ⇒ 该 id 不在 main 的 Counter 里 ⇒ 红；
    * 让某条 `D-xx` 在主表出现两次 ⇒ 计数 2 ⇒ 红；
    * 让某条只在分级表 ⇒ main 里没有它（主/分级集合不等）⇒ 红。

    ⚠️ **分级表按"该 id 至少一次"计，不是"恰好一次"**：`D-30` 是**两条**分级行
    （`D-30 ①` / `D-30 ②`，同一裁定的两个部分），把它压成一条会丢掉 ①/② 的区分。
    主表那边没有这个例外——**一个 id 只有一行**。
    ⚠️ "`D-` 行落在表格块之外"由上面的 `test_every_decision_row_sits_inside_a_markdown_table`
    管（它复用同一套 `_blocks` 分块）；这条只管**块内**的登记。
    """
    lines = DECISIONS.read_text("utf-8").splitlines()
    main, grading = _registration_counts(lines)

    every = set(main) | set(grading)
    assert every, "一个 D-xx 都没扫到——路径或分块大概不对"
    assert set(main) == set(grading), (
        "主表与分级表的条目集合不一致："
        f"只在主表 {sorted(set(main) - set(grading))}；"
        f"只在分级表 {sorted(set(grading) - set(main))}")
    doubled = sorted(ident for ident, count in main.items() if count != 1)
    assert not doubled, f"这些 D-xx 在主表出现了不止一次：{doubled}"
    ungraded = sorted(ident for ident in every if grading[ident] < 1)
    assert not ungraded, f"这些 D-xx 没有分级行：{ungraded}"


def _registration_counts(lines: list[str]) -> tuple[Counter[str], Counter[str]]:
    """`DECISIONS` 的（主表 Counter, 分级表 Counter）——两条用例共用的唯一统计口。

    按**表格块的列数**分表（6 格 = 主表、3 格 = 分级表），跳过表头与分隔行；
    一个数据行的 id 取**第一格里的第一个** `D-\\d+`（于是 `D-30 ①` 也算 `D-30`）。
    """
    main: Counter[str] = Counter()
    grading: Counter[str] = Counter()
    for block in _blocks(lines):
        width = len(_cells(block[0][1]))
        for _index, line in block[2:]:
            cells = _cells(line)
            if not cells:
                continue
            found = re.search(r"D-\d+", cells[0])
            if found is None:
                continue
            (main if width == 6 else grading)[found.group(0)] += 1
    return main, grading


def test_every_decision_referenced_in_docs_and_src_exists():
    """`docs/` 与 `src/` 里引用的每个 `D-\\d\\d+` 都必须在 `DECISIONS` 主表里登记过。

    为什么需要它：上一条只保证 `DECISIONS` **内部**一致——"文档引用的编号真的存在"是
    另一件事。实际发生过：计划 §Task T-g 的说明行引用了 **D-46**（"扣配额 + 写申请 +
    写成员行三件套被拆成两段，不是漏做"），而 `DECISIONS` 里 D-45 → D-47 直接跳号，
    **D-46 根本不存在** ⇒ 照计划去找的人找不到，T-g/T-h 落地时也没人会想起要登记。

    ⚠️ **只认两位及以上的编号**（`D-\\d{2,}`）：spec-1 §2.2 的 `D-1` / `D-2` / `D-3`
    是**那篇 spec 自己的**三条裁定（`seq` 是提交号 / `seq=0` 留给迁移基线 / 未提交的
    分配作废），与 `DECISIONS` 的 `D-01…` 是两套命名——把它们也当缺失会误报一堆。
    ⚠️ 例外：条目在 `DECISIONS` 里被明确标成"预留"时允许尚未进主表（本轮走的是
    "直接登记"那条路，所以今天没有预留条目）。
    """
    decisions_text = DECISIONS.read_text("utf-8")
    main, _grading = _registration_counts(decisions_text.splitlines())

    referenced: dict[str, set[str]] = {}
    for root in REFERENCE_ROOTS:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in (".md", ".py"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            label = _repo_label(path)
            for found in re.findall(r"D-\d{2,}", text):
                referenced.setdefault(found, set()).add(label)

    assert referenced, f"{[str(r) for r in REFERENCE_ROOTS]} 里一个 D-xx 引用都没扫到"
    missing = {ident: files for ident, files in referenced.items()
               if ident not in main
               and f"{ident} 预留" not in decisions_text}
    assert not missing, (
        "这些编号在 docs/ 或 src/ 里被引用，但 DECISIONS 主表里没有"
        "（也没有标成『预留』）：\n"
        + "\n".join(f"  {ident}: {sorted(files)}" for ident, files in sorted(missing.items())))


def _repo_label(path: Path) -> str:
    """把路径显示成仓库相对路径；**不在仓库里**时退回绝对路径。

    跨文档判据的"红法"探针会把扫描根换成临时目录——那时 `relative_to(REPO)` 会抛
    `ValueError`，而它不该把"探针跑不通"伪装成"判据红"。
    """
    try:
        return path.relative_to(REPO).as_posix()
    except ValueError:
        return path.as_posix()
