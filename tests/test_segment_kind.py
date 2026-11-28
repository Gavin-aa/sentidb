"""段类型注册表：**后缀不许撞**（多模型库的孤儿检测按后缀配对文件）。

C 批把老"文档库"引擎（含它的段表 `SegmentDirectory`）删掉后，这个文件只剩
**段类型注册表本身**的判据——`segment_kind.py` 仍然被多模型库使用（行段 / 图段 /
索引段的后缀与派生结构都从这里取），所以这条守卫必须留下。

历史：这个文件原有一整组"一次 `commit()` 覆盖三种模型"的用例，夹具是老引擎的
`SegmentDirectory`；那批用例随旧线一起删除了（见 C 批 ledger）。
"""

from __future__ import annotations

from sentidb.storage.segment_kind import SegmentKind, derived_suffixes, suffix_of


def test_every_kind_has_its_own_suffix_and_they_do_not_collide():
    """后缀不能撞——撞了的话孤儿检测会把一种段误认成另一种。"""
    suffixes = [suffix_of(kind) for kind in SegmentKind]
    assert len(set(suffixes)) == len(suffixes), f"主后缀有重复：{suffixes}"

    # 派生后缀也不能与**别类型**的主后缀相撞：孤儿检测是按后缀配对的，
    # `X.edges`（图段主文件）与某个类型的派生结构同名的话，孤儿报告会把
    # "这一份是主文件还是派生结构"搞混，而清理是照报告删文件的。
    derived = [suffix for kind in SegmentKind for suffix in derived_suffixes(kind)]
    assert not set(derived) & set(suffixes), (
        f"派生后缀撞上了别类型的主后缀：{sorted(set(derived) & set(suffixes))}")
    assert len(set(derived)) == len(derived), f"派生后缀有重复：{derived}"
