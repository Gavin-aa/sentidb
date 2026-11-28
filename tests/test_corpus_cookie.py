"""凭据的读取规则：**三个来源、一个顺序**，与爬虫对齐。

## 这个文件为什么存在

实测出来的坑：用户把知乎凭据写在 `data/.zhihu_cookie`（爬虫一直这么用、一直正常），
而**审批与 `mm-corpus-add` 永远 403** —— 因为 `corpus` 那边只读环境变量
`SENTIDB_ZHIHU_COOKIE`，**发出的请求根本没带凭据**。

403 看起来像"平台拒绝"，实际是"我们自己没带"。同一个凭据两处各读一套，正是本仓反复
栽的"同一契约多份实现"。判据钉的是**顺序与来源**，不是某个具体值。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from sentidb import corpus


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """每个用例从"三个来源都没有"开始，且工作目录在一个空临时目录里。

    清 cwd 是必须的：约定位置 `data/.zhihu_cookie` 是**相对当前工作目录**算的，
    而仓库根上真的有一个（用户自己的凭据）。不换目录，这条判据会读到真凭据、
    于是"没有凭据"那一格永远测不出来。
    """
    for name in (corpus.FETCH_COOKIE_ENV, corpus.FETCH_COOKIE_ENV_ALIAS,
                 corpus.FETCH_COOKIE_FILE_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def test_no_source_means_no_cookie() -> None:
    """三个来源都没有 ⇒ `None`（不是空串：调用方要能区分"没配"与"配了空的"）。"""
    assert corpus.read_cookie() is None
    assert "Cookie" not in corpus._fetch_headers()


def test_the_two_env_names_are_both_accepted_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """两个名字都认；**第一个赢**（顺序是契约的一部分，不是巧合）。"""
    monkeypatch.setenv(corpus.FETCH_COOKIE_ENV, "from-first")
    assert corpus.read_cookie() == "from-first"

    monkeypatch.setenv(corpus.FETCH_COOKIE_ENV_ALIAS, "from-alias")
    assert corpus.read_cookie() == "from-first", "第一个来源应当赢"

    monkeypatch.delenv(corpus.FETCH_COOKIE_ENV)
    assert corpus.read_cookie() == "from-alias"


def test_the_conventional_file_is_used_when_no_env_is_set(tmp_path: Path) -> None:
    """约定位置 `data/.zhihu_cookie`（相对 cwd）—— 这正是用户实际放凭据的地方。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".zhihu_cookie").write_text("from-file\n", encoding="utf-8")
    assert corpus.read_cookie() == "from-file"
    assert corpus._fetch_headers()["Cookie"] == "from-file"


def test_an_explicit_file_path_wins_over_the_conventional_one(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`SENTIDB_ZHIHU_COOKIE_FILE` 指定的文件优先于约定位置。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".zhihu_cookie").write_text("conventional", encoding="utf-8")
    other = tmp_path / "elsewhere.txt"
    other.write_text("explicit", encoding="utf-8")
    monkeypatch.setenv(corpus.FETCH_COOKIE_FILE_ENV, str(other))
    assert corpus.read_cookie() == "explicit"


def test_env_beats_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """环境变量优先于文件（环境变量是"这一次运行"的显式选择）。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".zhihu_cookie").write_text("from-file", encoding="utf-8")
    monkeypatch.setenv(corpus.FETCH_COOKIE_ENV_ALIAS, "from-env")
    assert corpus.read_cookie() == "from-env"


def test_a_blank_file_is_treated_as_absent(tmp_path: Path) -> None:
    """空文件等于没有：别把空串塞进 `Cookie` 头（那会让服务端报一个更难懂的错）。"""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".zhihu_cookie").write_text("   \n", encoding="utf-8")
    assert corpus.read_cookie() is None
    assert "Cookie" not in corpus._fetch_headers()
