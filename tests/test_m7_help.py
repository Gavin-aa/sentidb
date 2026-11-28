"""M7 / T-14：顶层 `--help` 的四层（读面 / 制品 / 运维 / 治理）。

## 这一组钉的是什么

1. **四层都在、顺序固定**：读面 → 制品 → 运维 → 治理。
2. **每条子命令恰好出现一次**：少了 = 有人在帮助里"消失"了；多了 = 说明与注册表分叉。
3. **分层名单覆盖注册表**：49 条之外的命令不许落到"其他（未归类）"里才被发现——
   新增命令忘了归类，这条用例直接红。
4. **每条子命令自己的 `--help` 一个字不变**：分层只作用于顶层那张表。
"""
from __future__ import annotations

import pytest

from sentidb import cli


def _help_text(argv: list[str]) -> str:
    import io
    from contextlib import redirect_stdout

    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = cli.main(argv)
    assert code == 0, code
    return buffer.getvalue()


@pytest.fixture(scope="module")
def top_help() -> str:
    return _help_text(["--help"])


def _registry() -> set[str]:
    parser = cli._build_parser()
    return set(cli._subcommand_names(parser))


def _entry_names(top_help: str) -> list[str]:
    """`--help` 里那张子命令表的条目名（按出现顺序）。"""
    names = _registry()
    out: list[str] = []
    for line in top_help.splitlines():
        if line.startswith("    ") and line.strip():
            head = line.strip().split()[0]
            if head in names:
                out.append(head)
    return out


def test_the_four_layers_appear_in_order(top_help):
    positions = []
    for title, _members in cli.TOP_HELP_LAYERS:
        header = f"── {title} ──"
        assert header in top_help, (title, top_help)
        positions.append(top_help.index(header))
    assert positions == sorted(positions), positions


def test_every_subcommand_appears_exactly_once(top_help):
    listed = _entry_names(top_help)
    assert sorted(listed) == sorted(_registry()), (
        set(_registry()) - set(listed), set(listed) - _registry())
    assert len(listed) == len(set(listed)), "同一命令在帮助里出现了两次"


def test_the_layer_list_covers_the_registry_exactly():
    """分层名单 = 注册表：既不许漏，也不许留鬼。"""
    classified = [name for _title, members in cli.TOP_HELP_LAYERS for name in members]
    assert len(classified) == len(set(classified)), "同一个命令被分进两层"
    assert set(classified) == _registry(), (
        "没归类：", _registry() - set(classified),
        "多出来（注册表里没有）：", set(classified) - _registry())


def test_nothing_falls_into_the_leftover_section(top_help):
    assert f"── {cli.TOP_HELP_LEFTOVER} ──" not in top_help, top_help


def test_a_subcommand_help_is_not_touched():
    """**底线**：每条子命令自己的 `--help` 仍由它自己的解析器渲染。

    ⚠️ 必须覆盖**带位置参数**的子命令（`mm-ws-add` / `mm-corpus-add`）：`add_subparsers()`
    缺省继承顶层解析器的类，那些子命令的 `positional arguments:` 一节会被四层重排拆坏——
    这正是本用例要抓的红样子。
    """
    for name in ("mm-info", "mm-relational", "mm-account", "mm-ws-add",
                 "mm-corpus-add", "mm-workspace"):
        text = _help_text([name, "--help"])
        assert text.startswith(f"usage: sentidb {name}"), text.splitlines()[0]
        assert "── 读面" not in text, text
        assert "── 制品" not in text, text
        assert "── 运维" not in text, text
        assert "── 治理" not in text, text
        # 层标题只可能来自顶层重排；子命令帮助里出现"──"就是被拆过
        assert "──" not in text, text
