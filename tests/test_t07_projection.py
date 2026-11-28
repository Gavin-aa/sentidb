"""T-07：`mm-vector --project 2`（手写 PCA 到二维）。

## 三条口径（这一组就是在钉它们）

1. **符号确定**：主成分里绝对值最大的分量取正 ⇒ 两次跑 `px` 同号。没有这条，界面每次
   刷新点都会左右翻转——而那种错看起来像"随机"。
2. **样本少 / 退化不静默**：`n < 2` ⇒ 3；零方差 / 解释方差 < 5% ⇒ 坐标照给 + 一行
   `低可信`（原因与数字都写出来）。
3. **坐标是合成列**：`--into` 把 `px` / `py` 写成 `synthetic`，`--from` 能读回来
   ⇒ "投影一次、反复画"成立，不必每次重算。
"""
from __future__ import annotations

import json

import pytest

from sentidb import appdb
from sentidb import projection
from sentidb import result as result_module
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 16
TEXTS = ("数据库系统概论", "分布式数据库", "机器学习导论", "深度学习实战", "舆情感知方法",
         "向量检索入门")


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index, text in enumerate(TEXTS):
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": 1, "comment_count": 0, "created_at": 20260301},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()
    return model


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def run(self, *extra: str):
        return self.cli("mm-vector", "--store", str(self.store),
                        "--app-db", str(self.app_db), *extra)

    def open_store(self):
        return MultiModelStore(str(self.store), embedding=HashingEmbedding(dim=DIM))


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
    return Env(tmp_path, app_db, store, alice, cli)


QUERY = ",".join(["0"] * (DIM - 1) + ["1"])


def _points(out: str) -> list[list[str]]:
    return [line.split() for line in out.splitlines()
            if line and not line.startswith("#") and not line.startswith("kind")]


# ---------------------------------------------------------------- 符号与确定性


def test_the_sign_rule_makes_the_largest_component_positive():
    """符号规则：主成分里**绝对值最大的分量取正**（审查：原用例恒真，什么也没钉）。

    三件事一起断：

    1. `_fix_sign` 本身：`[-2, 0.5]` ⇒ `[2, -0.5]`（最大绝对值那个分量翻正）；
       `[-0.5, 2]` 不动（最大绝对值已经是正的）。
    2. **判别力**：把 `_fix_sign` 换成恒等函数，坐标必须变——否则这条用例证明不了
       规则在起作用。
    3. 数据层面：沿 `(-3, 1)` 铺开的点，主成分方向的最大绝对值分量必须是正的。
    """
    assert projection._fix_sign([-2.0, 0.5]) == [2.0, -0.5]
    assert projection._fix_sign([-0.5, 2.0]) == [-0.5, 2.0]

    vectors = [[-3.0 * step, 1.0 * step] for step in range(1, 7)]
    with_rule = projection.project_2d(vectors)
    original = projection._fix_sign
    try:
        projection._fix_sign = lambda vector: vector        # 关掉规则
        without_rule = projection.project_2d(vectors)
    finally:
        projection._fix_sign = original
    assert with_rule["points"] != without_rule["points"], \
        "关掉符号规则之后坐标没变 ⇒ 这条用例没有判别力"

    # 数据层面：最大绝对值分量取正 ⇒ 第一主成分投影的"主方向"是正的
    xs = [point[0] for point in with_rule["points"]]
    assert max(xs, key=abs) > 0, xs


def test_two_runs_are_byte_identical(env):
    first = env.run("--vector", QUERY, "-k", "6", "--project", "2")
    second = env.run("--vector", QUERY, "-k", "6", "--project", "2")
    assert first[0] == 0 and second[0] == 0, (first, second)
    assert first[1] == second[1], "两次跑不一致 ⇒ 界面会左右翻转／点会乱跳"


def test_the_points_are_centered(env):
    code, out, err = env.run("--vector", QUERY, "-k", "6", "--project", "2")
    assert code == 0, (out, err)
    xs = [float(row[2]) for row in _points(out)]
    ys = [float(row[3]) for row in _points(out)]
    # 坐标四舍五入到 6 位 ⇒ 中心化只保证到那个量级
    assert abs(sum(xs) / len(xs)) < 1e-3, xs
    assert abs(sum(ys) / len(ys)) < 1e-3, ys


# ---------------------------------------------------------------- 边界


def test_one_point_cannot_be_projected(env):
    code, out, err = env.run("--vector", QUERY, "-k", "1", "--project", "2")
    assert code == 3, (out, err)
    assert "两个点" in err, err


def test_identical_vectors_are_marked_as_zero_variance(env):
    """零方差：坐标全 0 + 明说，**不许**给两个看起来正常的随机数。"""
    vectors = [[1.0] * 8 for _ in range(5)]
    result = projection.project_2d(vectors)
    assert result["points"] == [(0.0, 0.0)] * 5, result
    assert result["low_confidence"] and "零方差" in result["low_confidence"], result


def test_a_low_explained_ratio_is_flagged_not_hidden(monkeypatch):
    """解释方差低于阈值时**照给坐标但标 低可信**（阈值拔高来触发那一支）。

    不静默是这条的全部意义：两个几乎随机的数看起来和可信的坐标一模一样。
    """
    monkeypatch.setattr(projection, "MIN_EXPLAINED", 0.99)
    # 三个正交方向方差相当 ⇒ 前两维只能解释 ~2/3，低于 0.99 的阈值
    vectors = [[float(row), float(column), float((row + column) % 5)]
               for row in range(8) for column in range(8)]
    result = projection.project_2d(vectors)
    assert result["low_confidence"], result
    assert "低可信" in result["low_confidence"], result
    assert result["explained"][0] + result["explained"][1] < 0.99


def test_project_and_select_are_mutually_exclusive(env):
    code, out, err = env.run("--vector", QUERY, "-k", "3", "--project", "2",
                             "--select", "score")
    assert code == 3, (out, err)
    assert "--select" in err, err


# ---------------------------------------------------------------- 坐标能被带走


def test_the_coordinates_travel_with_into_and_can_be_read_back(env):
    code, out, err = env.run("--vector", QUERY, "-k", "6", "--project", "2",
                             "--into", "points")
    assert code == 0, (out, err)
    assert "制品：" in out, out

    store = env.open_store()
    try:
        result = result_module.read_result(store, "points")
    finally:
        store.close()
    # 坐标是**合成列** ⇒ 制品带得走、界面能画
    assert result.synthetic == ("px", "py"), result.synthetic
    assert len(result.rows) == 6, result.rows
    assert all("px" in row and "py" in row for row in result.rows), result.rows

    # 而且它还能被 `--from` 当候选池读回来（"投影一次、反复画"）
    code, out, err = env.run("--vector", QUERY, "-k", "3", "--from", "points")
    assert code == 0, (out, err)
    assert "from=制品 points" in out, out


def test_the_table_has_kind_src_id_px_py(env):
    code, out, err = env.run("--vector", QUERY, "-k", "6", "--project", "2")
    assert code == 0, (out, err)
    header = out.splitlines()[0].split()
    assert header == ["kind", "src_id", "px", "py"], header
    assert "解释方差" in out, out
    assert "符号是确定的" in out, out


# ---------------------------------------------------------------- `--all`（2026-11-18）


def test_all_projects_every_live_vector_row_in_scope(env):
    """`--all` 的点数 == 作用域内的**向量活行数**（从 `vector_live_rows()` 数，不写死）。

    这条是 `--all` 存在的理由：区屏「分布」要把**每条语料**都画出来，而
    `--similar + -k` 只能给出"最像的前 k 条"。所以判据不是"有点就行"，而是
    **不多不少**等于作用域内的活向量行——少一条就是静默丢了语料。

    同时断三件事：不需要 `--embedding`（`--all` 一条文本都不编码）、输出形状仍是
    `kind src_id px py`、两次跑逐字节相同（界面刷新不会点乱跳）。
    """
    store = env.open_store()
    try:
        scope = sorted(key for key in store.vector_live_rows()
                       if key.kind == "answer")
    finally:
        store.close()
    assert len(scope) == len(TEXTS), scope         # 夹具自己也不写死：6 条文本 ⇒ 6 行

    code, out, err = env.run("--all", "--project", "2", "--kind", "answer")
    assert code == 0, (out, err)
    points = _points(out)
    assert len(points) == len(scope), (len(points), len(scope), out)
    assert [row[:2] for row in points] == [[key.kind, str(key.src_id)]
                                           for key in scope], points
    assert "全部活行" in out, out                  # 作用域那行：不静默
    assert "# 投影：" in out, out

    again = env.run("--all", "--project", "2", "--kind", "answer")
    assert again[1] == out, "两次跑不一致 ⇒ 界面会点乱跳"


def test_all_without_a_kind_covers_every_kind(env):
    """不给 `--kind` ⇒ **跨全部 kind** 的全部活行（与 `vector_top_k` 的缺省口径一致）。"""
    store = env.open_store()
    try:
        total = len(store.vector_live_rows())
    finally:
        store.close()
    code, out, err = env.run("--all", "--project", "2")
    assert code == 0, (out, err)
    assert len(_points(out)) == total, (len(_points(out)), total)


def test_all_conflicts_are_all_usage_errors(env):
    """四条冲突各退 3，**消息要点名那个开关**（不静默收下一个自相矛盾的 argv）。

    `-k` 那条尤其要钉：`-k 10` 与缺省值相同，靠"值 != 缺省"判会把 `--all -k 10`
    放过去——所以 `-k` 的 Action 记 `k_given`。
    """
    cases = [
        (("--all", "--project", "2", "--similar", "数据库", "--embedding", "hash"),
         "--similar", "两个条件源"),
        (("--all", "--project", "2", "--vector", QUERY), "--vector", "两个条件源"),
        (("--all",), "--project", "投影"),
        (("--all", "--project", "2", "-k", "3"), "-k", "冲突"),
    ]
    for argv, needle, reason in cases:
        code, out, err = env.run(*argv)
        assert code == 3, (argv, code, out, err)
        assert needle in err, (argv, err)
        assert reason in err, (argv, err)


def test_the_two_backends_agree():
    """`fast=True`（numpy）与纯 Python 是**同一份 PCA**：坐标差 < 1e-6、符号一致。

    没有这条，"给 `--all` 换个更快的后端"就等于悄悄换了一套坐标——而两套坐标都
    看起来正常，没人会发现界面的点与上一次不一样。
    """
    vectors = [[float((row * 7 + column * 13) % 11), float(row), float(column % 5),
                float((row * column) % 9)] for row in range(40) for column in range(3)]
    slow = projection.project_2d(vectors)
    fast = projection.project_2d(vectors, fast=True)
    assert len(fast["points"]) == len(slow["points"])
    assert max(abs(a[0] - b[0]) for a, b in zip(slow["points"], fast["points"])) < 1e-6
    assert max(abs(a[1] - b[1]) for a, b in zip(slow["points"], fast["points"])) < 1e-6
    assert fast["explained"] == pytest.approx(slow["explained"], abs=1e-9)
    assert fast["low_confidence"] == slow["low_confidence"]
