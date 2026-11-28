"""M3c：N-07 随机抽样（`--random N` / `--random-seed`）的判据。

## 三条口径（与实现一致）

1. **先筛、再抽、再排**：`--where` / `--workspace` / `--from` / 时间窗先跑完；随机只决定
   "从结果集里取哪几条"，`--order` 只决定**这几条的显示顺序**。
2. **可复现**：缺省种子写死（`DEFAULT_RANDOM_SEED`），`--random-seed` 换样本；同一份库、
   同一组参数、同一个种子 ⇒ 两次跑**逐行相同**。
3. **与 `--limit` 无关**：`--random 50 --limit 10` = 随机取 50 条、再显示前 10
   （所以"抽样"与"分页"是两个旋钮，不是一个）。

## 为什么要"随机"，而不是"随便取前 N 条"

N-07 那个门的场景是"我不知道要什么，随便看看"。按主码/时间取前 N 条永远只看得到同一撮
东西；而**可复现**的随机才是"我看到了 3 条可疑的"能被人复述的前提。
"""
from __future__ import annotations

import pytest

from sentidb import appdb
from sentidb.cli import DEFAULT_RANDOM_SEED
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8
COUNT = 8


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for src in range(1001, 1001 + COUNT):
        text = f"正文 {src}"
        store.put(EntityKey("answer", src),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": src - 1000, "comment_count": 0, "created_at": src},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


class Env:
    def __init__(self, app_db, store, cli) -> None:
        self.app_db = app_db
        self.store = store
        self.cli = cli

    def run(self, *argv: str):
        return self.cli("mm-relational", "--store", str(self.store),
                        "--app-db", str(self.app_db), "--kind", "answer",
                        "--select", "src_id", *argv)


@pytest.fixture
def cli(capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def env(tmp_path, cli) -> Env:
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return Env(app_db, store, cli)


def _ids(out: str) -> list[str]:
    """数据行的第一格（跳过表头与 `#`/`#!` 说明行）。"""
    return [line.split()[0] for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("answer.")
            and not line.startswith("src_id")]


def test_random_takes_n_and_is_reproducible_with_the_default_seed(env):
    code, out, err = env.run("--random", "3")
    assert code == 0, (out, err)
    picked = _ids(out)
    assert len(picked) == 3, out
    assert f"seed={DEFAULT_RANDOM_SEED}" in out, out
    assert "随机抽样：从 8 条里取 3 条" in out, out

    again = _ids(env.run("--random", "3")[1])
    assert again == picked, "同一个缺省种子，两次跑必须逐行相同"


def test_a_different_seed_gives_a_different_sample(env):
    """换种子就是换样本（否则 `--random-seed` 是个假旋钮）。"""
    first = _ids(env.run("--random", "3")[1])
    others = set()
    for seed in range(1, 12):
        others.add(tuple(_ids(env.run("--random", "3", "--random-seed", str(seed))[1])))
    assert tuple(first) not in others, (first, others)
    assert len(others) > 1, others


def test_random_is_applied_after_the_filters(env):
    """先筛再抽：`--where` 把范围压到 3 条，`--random 5` 只能给这 3 条（不是全库 8 条里抽）。"""
    code, out, err = env.run("--where", "voteup_count <= 3", "--random", "5")
    assert code == 0, (out, err)
    assert sorted(_ids(out)) == ["1001", "1002", "1003"], out
    assert "从 3 条里取 3 条" in out, out


def test_limit_pages_within_the_sample(env):
    """`--random 50 --limit 10` 的语义：随机取 **50** 条，再显示前 10。"""
    code, out, err = env.run("--random", "5", "--limit", "2")
    assert code == 0, (out, err)
    assert len(_ids(out)) == 2, out
    assert "从 8 条里取 5 条" in out, out
    assert "匹配 8 条" in out, out          # 分母仍是筛完的条数，不是抽样后的


def test_order_only_decides_the_display_order_of_the_sample(env):
    """`--order` 只排**抽到的那几条**：抽到的集合不变，只是顺序按 `--order` 来。"""
    plain = set(_ids(env.run("--random", "4")[1]))
    ordered = _ids(env.run("--random", "4", "--order=-src_id")[1])
    assert set(ordered) == plain, (plain, ordered)
    assert ordered == sorted(ordered, reverse=True), ordered


def test_random_without_more_rows_than_asked_returns_all(env):
    code, out, err = env.run("--random", "50")
    assert code == 0, (out, err)
    assert len(_ids(out)) == COUNT, out


def test_bad_random_arguments_are_usage_errors(env):
    code, out, err = env.run("--random", "0")
    assert code == 3, (out, err)
    assert "正整数" in err, err
    code, out, err = env.run("--random-seed", "3")
    assert code == 3, (out, err)
    assert "--random" in err, err


def test_without_random_the_output_is_unchanged(env):
    """不给 `--random` ⇒ 一个字节不变：没有抽样说明行、分母 = 页大小、按主码升序。"""
    code, out, err = env.run()
    assert code == 0, (out, err)
    assert "随机抽样" not in out, out
    assert _ids(out) == [str(1001 + index) for index in range(COUNT)], out
