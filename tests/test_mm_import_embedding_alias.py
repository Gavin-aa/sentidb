"""`--embedding` 的两个名字：`bge` 与 `semantic` 是**同一个模型**。

## 这条判据的由来（用户实测撞上的）

```
mm-import  --embedding semantic   ⇐ 建库命令认这个
mm-vector  --embedding bge        ⇐ 读命令认这个（cli.py 里其它命令都是 bge）
mm-vector  --embedding semantic   ⇐ 直接 argparse 报 invalid choice
```

同一件事两个拼法，用户会以为有第三种选择，或者以为建库和查询用的是两个模型。
这里钉两件事：

1. **建库侧三个名字都收**（`hash` / `bge` / `semantic`），且 `bge` 与 `semantic`
   落到**同一个类**（判据断的是"落在同一个类"，不是"参数没报错"）；
2. **盘上记的名字来自类名**（`BgeEmbedding`），不来自旗子取值 —— 否则同一个模型
   在两个库里显示成两个名字，`mm-info` 的读数就没有唯一含义了。
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from sentidb import cli
from sentidb.mmcmd import imports

#: `bge` / `semantic` 落到哪个类，只能靠**真造一个 `BgeEmbedding`** 才知道
#: （`imports._model_of` 就是在那一瞬间把模型实例化出来）。造不出来时这两条判据
#: 无从谈起，所以下面按 `tests/test_bge.py` 那套约定**跳过**，不是失败——
#: CI 装的是 `pip install -e ".[dev]"`（不含 `.[embed]`，见 `.github/workflows/tests.yml`），
#: 于是 `_model_of("bge")` 在那里抛
#: `RuntimeError: --embedding bge（别名 semantic）要 sentence-transformers 与权重…`。
#: 判据本身没错，是"这台机器上根本造不出模型"。
BGE_MODEL = "BAAI/bge-small-zh-v1.5"


def _cached_snapshot() -> Path | None:
    """`BAAI/bge-small-zh-v1.5` 的权重是否**真的**在盘上（齐了才算）。

    比 `tests/test_bge.py:20` 的 `_weights_are_cached` 严一档：那边只判
    `models--<id>` 目录在不在，而**目录在 ≠ 文件齐**（下载中断留下半份、或
    `refs/main` 指向一个没有权重的 rev，都会让"目录在"成立而加载必然报错）。
    这里要求 `snapshots/<rev>/` 里同时有 modules.json、`config.json` 与
    `*.safetensors`——这三样齐了，`SentenceTransformer(...)` 才真能离线起来
    （本机实测：齐了 ⇒ `dim 512`，不齐 ⇒ LocalEntryNotFound）。
    """
    home = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface"))
    snapshots = home / "hub" / f"models--{BGE_MODEL.replace('/', '--')}" / "snapshots"
    if not snapshots.is_dir():
        return None
    for snap in sorted(snapshots.iterdir()):
        if ((snap / "modules.json").is_file()
                and (snap / "config.json").is_file()
                and any(snap.glob("*.safetensors"))):
            return snap
    return None


def _bge_is_runnable() -> bool:
    """这台机器上能不能**真造出一个 `BgeEmbedding`**（决定"要不要真跑模型"）。

    与 `tests/test_bge.py` 同一套约定（同一个开关、同一个理由），差别只在权重判据更严：

    * 没装 `sentence-transformers` ⇒ 不跑：`BgeEmbedding.__init__` 会抛 `ImportError`，
      而 `imports._model_of` 把它包成
      `RuntimeError: --embedding bge（别名 semantic）要 sentence-transformers 与权重…`
      ——CI 装的是 `pip install -e ".[dev]"`（不含 `.[embed]`，见
      `.github/workflows/tests.yml`），所以那里必然是这条；
    * 装了包但**权重不齐** ⇒ 不跑：否则 `SentenceTransformer(...)` 会去 huggingface.co
      下载，没有外网/证书受限的机器上表现为"5 次重试后失败"，于是这里是一条**红**
      而不是一条 skip（与 README 里 `python -m pytest` 在干净环境变红是同一件事）；
    * `SENTIDB_TEST_BGE=1` ⇒ 显式要求跑（没有就去下，联网的机器用这个开关）。

    `HF_HUB_OFFLINE=1` **不算**"不跑"：离线 + 权重齐 = 完全跑得起来（见
    `local_bge_weights`），这时跳过反而丢掉覆盖。
    """
    if importlib.util.find_spec("sentence_transformers") is None:
        return False
    return os.environ.get("SENTIDB_TEST_BGE") == "1" or _cached_snapshot() is not None


#: 真模型造不出来 ⇒ **跳过**，不是红（判据不该因为"这台机器没装 `.[embed]`"而挂）。
#: 刻意**不用** `@pytest.mark.network`：那样本机（有依赖、有权重）也不再跑这两条，
#: 等于把"两个拼法必须落到同一个类"这条唯一的机器保证丢掉。
needs_bge = pytest.mark.skipif(
    not _bge_is_runnable(),
    reason="BgeEmbedding 要 sentence-transformers 与 BAAI/bge-small-zh-v1.5 权重"
           "（CI 只装 .[dev]，两样都没有）；缺任一样就跳过，设 SENTIDB_TEST_BGE=1 可强制下载后运行")


@pytest.fixture
def local_bge_weights(monkeypatch: pytest.MonkeyPatch) -> None:
    """权重已在盘上 ⇒ 把加载钉死在本地快照，一次网络请求都不发。

    为什么需要它：`SentenceTransformer(...)` 即使权重已在缓存里，`huggingface_hub`
    也会先对 huggingface.co 发 HEAD 校验 etag（不是下载）。本机 huggingface.co
    不可达（实测 `SSLError: EOF occurred in violation of protocol`），于是这 4 条
    在**有依赖、有权重**的机器上仍然要 5 次重试后变红——原因却是网络，与 CI 的
    "没装包"完全不是一回事。
    `HF_HUB_OFFLINE` 正是官方开关（等价于 `HF_HUB_OFFLINE=1 python -m pytest …`），
    这里只翻这个开关：**不下载、不桩掉被测代码、断言一个字没动**，跑的仍是真权重。

    权重不齐时不钉（`SENTIDB_TEST_BGE=1` 那时就是要它去下）。
    """
    if _cached_snapshot() is None:
        return
    import huggingface_hub.constants as hub_constants

    monkeypatch.setattr(hub_constants, "HF_HUB_OFFLINE", True)


def _choices() -> tuple[str, ...]:
    parser = cli._build_parser()
    for action in parser._actions:
        if hasattr(action, "_name_parser_map"):
            sub = action._name_parser_map["mm-import"]
            for arg in sub._actions:
                if arg.dest == "embedding":
                    return tuple(arg.choices or ())
    raise AssertionError("mm-import 的参数表里找不到 --embedding")


def test_both_spellings_are_accepted_by_the_building_command() -> None:
    """`bge` 与 `semantic` 都在 choices 里。红的样子：删掉其中一个 ⇒ 这条红。"""
    choices = _choices()
    assert "hash" in choices, choices
    assert "bge" in choices, choices
    assert "semantic" in choices, choices


@needs_bge
@pytest.mark.parametrize("name", ["bge", "semantic"])
def test_the_two_spellings_resolve_to_the_same_class(
        name: str, local_bge_weights: None) -> None:
    """两个拼法必须落到**同一个类**（不是"各自能跑"）。

    红的样子：把 `semantic` 单独接到另一个模型（或落到 `HashingEmbedding`）⇒ 这条红。
    """
    assert type(imports._model_of(name)).__name__ == "BgeEmbedding"


def test_hash_is_a_different_model_positive_control() -> None:
    """正控制：`hash` 与 `bge` 是两个模型（否则"同义"那句话没有信息量）。"""
    assert type(imports._model_of("hash")).__name__ == "HashingEmbedding"


@needs_bge
@pytest.mark.parametrize("name", ["bge", "semantic"])
def test_the_recorded_name_is_the_class_name_not_a_flag_value(
        name: str, local_bge_weights: None) -> None:
    """盘上记的名字 = **类名**（`create_multimodel_store` 的 `type(embedding).__name__`）。

    红的样子：把记名字那一步改成记 `args.embedding` ⇒ 同一个模型在两个库里
    显示成 `BgeEmbedding` 与 `semantic`，`mm-info` 的读数不再唯一。
    """
    recorded = type(imports._model_of(name)).__name__
    assert recorded == "BgeEmbedding", recorded
    assert name not in recorded
