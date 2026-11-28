"""**D-98**：`mm-verify` 的结论句必须带**适用范围**，且末尾说清它不回答什么。

## 这条判据的由来（02 设计实测，不是设想）

同一份真库上，`mm-verify` 打的是「结论：没发现问题。」而那一时刻它还有：

```
8 列 100% 是 NULL（answer.excerpt / answer.like_count / user.voteup_count …）
1 条外键悬空（pin.source_pin_id 指向不存在的 pin）
1 条实体没有向量（answer/2087594052220932233，正文是空串）
最近似的标注正例只有 2 个（answer.is_collapsed）
```

**四件事没有一件是它的领域** —— 它验的是"派生结构（索引 / 向量投影 / 边段）与事实
来源对不对得上"。但「没发现问题」这五个字会被读成「数据是干净的」。

02 还给了更狠的一条：在两个**规模差 220 倍**的库上（324 份录制 vs 全量 71,812 份），
它打的是**同一句话**。⇒ 这句话必须自己说明它证明了什么、没证明什么。

## 三条判据

* **V-9**：干净库上，结论里必须有「派生结构」与「仅限这一层」——只说「没发现问题」不够。
* **V-10**：输出里必须有一句"适用边界"，**点名它不回答的那几件事**（全空列 / 悬空外键 /
  缺向量），并把"这份库能回答什么"指给 `mm-profile`。
* **V-11（正控制）**：有缺口时**不许**出现「派生结构没发现问题」——否则"带范围"
  就变成了无条件前缀，等于没改。
"""

from __future__ import annotations

from pathlib import Path

from test_mm_verify import _answers_and_a_user, env  # noqa: F401（复用既有夹具）


def test_the_conclusion_names_its_scope(tmp_path, env) -> None:
    """**V-9**：干净库的结论里要有范围。

    红的样子：把结论句改回「结论：没发现问题。」⇒ 这条红（`'派生结构' not in out`）。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    code, out, err = env.verify(library)
    assert code == 0, (code, out, err)
    assert "没发现问题" in out, out
    assert "派生结构" in out, out
    assert "仅限这一层" in out, out


def test_the_output_says_what_this_command_does_not_answer(tmp_path, env) -> None:
    """**V-10**：那句边界必须点名三件事，并把"能回答什么"指给画像命令。

    红的样子：删掉那句边界 ⇒ 这条红；只写"仅供参考"而不点名 ⇒ 也红（那等于没说）。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    code, out, _err = env.verify(library)
    assert code == 0, code
    assert "适用边界" in out, out
    for needle in ("全空列", "悬空外键", "缺向量"):
        assert needle in out, (needle, out)
    assert "mm-profile" in out, out


def test_a_dirty_library_never_claims_the_structures_are_clean(tmp_path, env) -> None:
    """**V-11（正控制）**：有缺口时不许出现"派生结构没发现问题"。

    红的样子：把带范围的那句放到无条件分支（缺口时也印）⇒ 这条红。
    它同时是 V-9 的反面：只加前缀不改分支，"带范围"就是一句空话。
    """
    library = tmp_path / "store"
    _answers_and_a_user(library, with_vectors=True)
    indexes = sorted(Path(library).glob("idx-*.btree"))
    assert indexes, "夹具里应该有索引文件"
    indexes[0].unlink()

    code, out, err = env.verify(library)
    assert code == 4, (code, out, err)
    assert "派生结构没发现问题" not in out, out
