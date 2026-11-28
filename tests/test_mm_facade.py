"""门面（Task 15）：`MultiModelStore` 的第一个**生产调用方**——CLI 子命令 `mm-hybrid`。

线 5 到 Task 14 为止的 showcase **只有测试调用方**（Task 14 交付当天的实测：
`git grep -n "MultiModelStore" -- src/sentidb/cli.py src/sentidb/web.py` **0 行**）。
"建了没有调用方"正是 spec §1.2 给这个项目定的那一条病，所以这个文件钉的不是
"库还能不能跑"（那是 `test_multimodel_query.py` 的事），而是**"用户敲得出来"
这件事本身**：

1. **库记得住自己是谁建的**——同维度、不同模型的向量被静默当成同一个空间，
   是线 4 已经付过代价的那一种错（`cli.py` 里写着裁定："这种错必须在**开库时**报出来"）。
2. **这条命令上没有 content-id 桥**——"三个投影同属一个库、同一个提交点，所以没有桥
   要有人维护"是本方案的全部主张（spec §4.5）。主张必须是**可核对的读数**，
   不是"我说没有就没有"，所以第 2 条断的是 `--content-ids` 这个词**不在** `--help` 里，
   并且**同时**断线 4 的 `hybrid` 里**有**它（否则"把两条子命令都删掉"的实现也能过）。
3. **CLI 不许是第二份实现**——同一条查询，CLI 打出来的行与直接调 API 逐行相同、
   **顺序也相同**；`--explain` 打出来的计划与真跑那次逐字相同。
4. **建库走的是生产那条路**——`loader.create_multimodel_store` + `load_all_multimodel`，
   不是手工 `create()`。只测手工路的话，"生产写入方永远不记模型名"的实现照样全绿。

## 夹具与 `test_multimodel_query.py` 的关系

本文件**照抄** `test_multimodel_query.py` 的那套小库（同一个 `_load` 的建法、
同一批 `RANK` / `CANDIDATES` 口径），**不另立一套**。理由不是省事：两套夹具的差别
会变成"CLI 路对、API 路错"这种谁都看不懂的红，而 CLI 与 API 本来就必须走在
同一份数据上才谈得上"逐行相同"。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from sentidb import cli as cli_module
from sentidb import multimodel as multimodel_module
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader
from sentidb.embedding.hashing import HashingEmbedding

# 夹具与常量**从 `test_multimodel_query.py` 直接取**（同一个 `_load`、同一批 `RANK` /
# `CANDIDATES` 口径）：那是本仓库既有的那套小库，另立一套的差别会变成"CLI 路对、API 路错"
# 这种谁都看不懂的红。`tests/` 下没有 `__init__.py`，pytest 把测试文件所在目录放进
# `sys.path`，所以这是直接 import 而不是"应该有这么个包"。
from test_multimodel_query import CANDIDATES, K, MIN_VOTEUP, QUERY, SEED_USER, _load
# 迁移那一路的夹具**同样直接取**（`tests/test_oracle.py` 的 `_migration_raw`）：
# 见 `test_a_store_built_by_the_loader_records_the_model` 的 docstring。
from test_oracle import _migration_raw


class BgeEmbedding:
    """**假对象**——这个类只是"类名与建库时记下的那个不同"的一个实例。

    绝不在这里真加载 bge：`cli.py:172` 写着那件事（`import sentence-transformers`
    与数百 MB 权重）。被检的是**名字对不对**，不是"向量算得准不准"，所以 `embed`
    返回一组固定维度的常量就够；真去加载权重只会让这个文件在没装权重的机器上红，
    而那个红与"门面接没接上"毫无关系。

    `dim` 是**模型自报的维度**——真 `BgeEmbedding` 也是这么从权重上读出来一个数
    （构造参数里没有它）。这里声明 **2**，与它 `embed` 出来的向量一致；要考"维度不符"
    那一格时，用例把它**临时改大**（`test_the_bge_path_says_both_numbers_…`）——
    那时它才与库不一致，而**类名照样是同一个**（库里记的就是这个名字）。
    """

    dim = 2

    def embed(self, texts):
        return [[0.5, 0.5] for _ in texts]


# ---------------------------------------------------------------- Step 1：库记得住是谁建的


def test_a_store_built_by_another_model_refuses_to_open(tmp_path):
    """库有记录 + 传了 embedding + 名字不同 ⇒ **开库当场报错**。

    两个方向都断：只断一个方向，一个"只在 A 建 B 开时报错、反过来放行"的实现照样过，
    而两个方向是同一句判据（"两个模型的向量不在同一个空间"），没有理由不对称。
    """
    by_hash = tmp_path / "by_hash"
    built = MultiModelStore(by_hash, embedding=HashingEmbedding(dim=2))
    built.create(embedding_name="HashingEmbedding")
    built.close()

    by_bge = tmp_path / "by_bge"
    built = MultiModelStore(by_bge, embedding=BgeEmbedding())
    built.create(embedding_name="BgeEmbedding")
    built.close()

    # hash 建的库，拿 bge 去开
    with pytest.raises(ValueError, match="不在同一个空间"):
        MultiModelStore(by_hash, embedding=BgeEmbedding())
    # bge 建的库，拿 hash 去开（反方向）
    with pytest.raises(ValueError, match="不在同一个空间"):
        MultiModelStore(by_bge, embedding=HashingEmbedding(dim=2))


def test_a_store_without_a_recorded_model_still_opens(tmp_path):
    """库**没有**记录 + 传了 embedding ⇒ **不抛**，且 `embedding_recorded is None`。

    这一条钉的是"**老库是常态，不是错**"：Task 14 从真数据迁出来的库没有这一段，
    把"没记录"当成错会当场打红那些库。裁定是**开库不报错、但把它报出来**
    （报出来的那一步在 CLI 上，见下面 `mm-hybrid` 的用例）。
    """
    path = tmp_path / "no_record"
    built = MultiModelStore(path, embedding=HashingEmbedding(dim=2))
    built.create()                      # embedding_name 不给 = 建库时没说是谁
    built.close()

    store = MultiModelStore(path, embedding=BgeEmbedding())
    try:
        assert store.embedding_recorded is None
    finally:
        store.close()


def test_create_records_the_model_name(tmp_path):
    """建库后**重新打开**（模拟另一个进程）⇒ 记下的名字还在。

    不断 `create` 的返回值、也不断刚建完那个实例的内存属性：那对一个"只改了内存属性、
    没写盘"的实现**恒真**，而这个属性的全部用处就是给**下一个进程**读的。
    """
    path = tmp_path / "recorded"
    built = MultiModelStore(path, embedding=HashingEmbedding(dim=2))
    built.create(embedding_name="HashingEmbedding")
    built.close()

    store = MultiModelStore(path)       # 打开它不需要模型
    try:
        assert store.embedding_recorded == "HashingEmbedding"
    finally:
        store.close()


def test_a_store_built_by_the_loader_records_the_model(tmp_path):
    """**生产路径**建出来的库，盘上真的记着建它的模型——这一条是本 Task 的要害。

    为什么非要用 `load_all_multimodel` 建一次库：上面那条 `test_create_records_the_model_name`
    是手工 `create(embedding_name=…)`，它对一个"**生产写入方永远不记**"的实现**恒真**——
    而实测出来的洞正是那一个：`loader` 建库时没传 `embedding_name=`（G121 现象一），
    于是真库迁出来盘上永远没有 `embedding` 这一段 ⇒ `embedding_recorded is None` ⇒
    开库时那道"同维度、不同模型"的校验**在生产上一次都跑不到**。
    夹具**直接复用 `tests/test_oracle.py` 那份迁移夹具与建法**（`_migration_raw` +
    `create_multimodel_store` + `load_all_multimodel`），不另立一套：两套夹具的差别会变成
    "这条路记、那条路不记"这种谁都看不懂的红。

    断三样，缺一不可：
    * **重新打开**（模拟另一个进程）⇒ `embedding_recorded == "HashingEmbedding"`；
      不断刚建完那个实例的内存属性——那对一个"只改了内存属性"的实现恒真。
    * 拿**同一个模型**开 ⇒ 不抛（这道闸不许误伤正主）。
    * 拿**类名不同**的模型开 ⇒ `ValueError`：这一条才证明**闸在这个库上真的是活的**。
      只断"盘上有一段记录"的话，一个"记了、但校验被短路掉"的实现照样过——
      而这个 Step 的全部意义就是那道校验要能触发。

    `create_multimodel_store(…, embedding=…)` 那个实参也不是夹具编的：
    生产调用方 `scripts/migrate_line5_task14.py` 就是这么建的（`MM_MODEL`）。
    """
    raw = _migration_raw(tmp_path)
    path = tmp_path / "mm"

    built = loader.create_multimodel_store(path, embedding=HashingEmbedding(128))
    # 载入器这里**不给** `embedding=`：用的就是建库时声明的那个（`load_all_multimodel`
    # 的 docstring 写了这个顺序）——盘上记的名字与实际算向量的模型因此只能是同一个。
    loader.load_all_multimodel(built, raw)
    built.close()

    store = MultiModelStore(path, embedding=HashingEmbedding(128))
    try:
        assert store.embedding_recorded == "HashingEmbedding"
    finally:
        store.close()

    with pytest.raises(ValueError, match="不在同一个空间"):
        MultiModelStore(path, embedding=BgeEmbedding())


# ---------------------------------------------------------------- Step 2：CLI 门面


@pytest.fixture(scope="module")
def facade(tmp_path_factory):
    """建库一次（**与 `test_multimodel_query.mq` 同一个建法、同一批常数**），只读地用。

    与那个夹具只差一处：`create(embedding_name="HashingEmbedding")`。这个文件检的正是
    "库记不记得住自己是谁建的"，所以夹具必须记上——不记的话 `--embedding`
    那条路上的模型校验**一次都不会跑到**（`embedding_recorded is None` ⇒ 直接放行），
    而"生产上永远跑不到的闸"正是本 Task 要治的那一类。
    """
    path = tmp_path_factory.mktemp("mm_facade") / "mm"
    store = MultiModelStore(path)
    store.create(embedding_name="HashingEmbedding")
    _load(store)
    store.close()
    return path


def _sub(name: str) -> argparse.ArgumentParser:
    """从注册表里取某条子命令自己的 parser（`--help` 的落点）。"""
    parser = cli_module._build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices[name]
    raise AssertionError("parser 里没有子命令注册表")


def _order_choices(parser: argparse.ArgumentParser) -> list:
    """某条子命令 `--order` 的可选值（**按参数表读**，不读 help 文本）。"""
    for action in parser._actions:
        if action.dest == "order":
            return list(action.choices)
    raise AssertionError(f"{parser.prog} 的参数表里没有 --order")


def _run_cli(argv: list) -> int:
    """跑一次 CLI：**真模型、真开库，一个桩都不打**。

    Task 18 之前这里必须把 `_embedding` 打桩成 2 维的 hash——夹具的向量空间是 2 维
    （`test_multimodel_query.answer_vector` 就是二维），而真的 hash 是 `HASH_DIM = 512`
    ⇒ 不打桩就会报"查询向量有 512 维，而这个库的向量空间是 2 维"。**那正是本 Task 要治的
    缺陷**（`--embedding hash` 猜了一个维度而不是读库的），所以现在**不再打桩**：
    hash 那个维度由库自己说，2 维的库就该建 2 维的模型。

    打桩在这个文件里只应该留在**必须打桩**的地方：真 `bge` 要几百 MB 权重，
    而这里被检的是"**库记得住是谁建的**"与"维度对不对得上"，不是名次准不准。

    **T-d 起 `mm-*` 一律要求登录**：这里先**真的**登录一次（走 `appdb` 的 API，不打字），
    session 绑到 argv 里那个 `--store`。app.db 放在 store 目录**之外**（`<store>.authz/`），
    不改被测库的任何字节。
    """
    import sentidb.appdb as appdb

    store = Path(argv[argv.index("--store") + 1])
    app_db = store.parent / f"{store.name}.authz" / "app.db"
    if not app_db.is_file():
        principal_id = appdb.bootstrap_admin(app_db, "alice", "pw")
    else:
        connection = appdb.connect(app_db)
        try:
            row = connection.execute(
                "SELECT id FROM principal WHERE name = ?", ("alice",)).fetchone()
            principal_id = int(row[0])
        finally:
            connection.close()
    appdb.write_session(app_db, principal_id, store=store)
    return cli_module.main([*argv, "--app-db", str(app_db)])


def _mm_argv(facade, *extra: str) -> list:
    return ["mm-hybrid", "--store", str(facade), "--follower", SEED_USER,
            "--min-voteup", str(MIN_VOTEUP), "--query", "这句话", "-k", str(K), *extra]


def _option_strings(parser: argparse.ArgumentParser) -> set:
    """某条子命令**参数表里**的全部选项名（`--content-ids` 这类）。"""
    out: set = set()
    for action in parser._actions:
        out |= set(action.option_strings)
    return out


def test_mm_hybrid_has_no_bridge(capsys):
    """新的 `mm-hybrid` **没有**线 4 的两库桥参数：一条命令、一个库、三个投影。

    **为什么只断元信息不够**：一个"选项注册在别处"的实现能过。所以把桥的参数敲上去，
    argparse **当场拒收**（退出码 3 = 用法错误）——那是"这个参数不存在"的可观测形式。
    """
    assert "--content-ids" not in _option_strings(_sub("mm-hybrid"))

    code = cli_module.main(["mm-hybrid", "--store", "不管哪个库", "--follower", "u1",
                            "--query", "这句话", "--content-ids", "bridge.jsonl"])
    assert code == 3, "敲上桥的参数必须当场被拒（argparse 的用法错误 = 3）"
    assert "--content-ids" in capsys.readouterr().err


def test_the_order_choices_come_from_the_multimodel_module():
    """`mm-hybrid --order` 的可选值只从 `multimodel.HYBRID_ORDERS` 来（一处定义、零份转述）。"""
    assert set(_order_choices(_sub("mm-hybrid"))) == set(multimodel_module.HYBRID_ORDERS)


def test_the_cli_and_the_api_agree_row_by_row(facade, capsys):
    """同一个库、同一条查询：CLI 打出来的行与直接调 API **逐行相同、顺序也相同**。

    **顺序也要相同**：只比集合的话，一个"顺手又排了一次序"的 CLI 照样过——而那就是
    第二份实现（迟早与第一份不一致，且不一致时什么都不报错）。
    """
    assert _run_cli(_mm_argv(facade)) == 0
    out = capsys.readouterr().out
    cli_rows = [line for line in out.splitlines() if "\t" in line]
    assert cli_rows, out                     # 夹具前提：真的打出了行

    store = MultiModelStore(facade, embedding=HashingEmbedding(dim=2))
    try:
        result = store.hybrid("这句话", follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    finally:
        store.close()
    api_rows = [f"{row['score']:.4f}\t{row['src_id']}\t{row.get('body_text', '')}"
                for row in result]
    assert cli_rows == api_rows
    assert result.returned == K, "夹具前提：这条查询本来就够 k 条"


def test_explain_prints_the_same_plan_as_the_run(facade, capsys):
    """`--explain` 打出来的那几行与真跑那一次**逐字相同**，且那三个数是**计划对象里的**。

    两件事缺一不可：
    * "两次相同"挡的是"explain 与 run 各写一份打印"（两处迟早漂移，而漂移的表现是
      "计划里说关系先、真跑走了向量先"）；
    * "数等于 `plan` 的属性"挡的是"两处都打印同一个写死的常数"（那种实现让上一条恒真）。
    """
    prefix = ("计划：", "关系侧候选：", "代价：", "理由：")

    def plan_lines(text: str) -> list:
        return [line for line in text.splitlines() if line.startswith(prefix)]

    assert _run_cli(_mm_argv(facade, "--explain")) == 0
    explained = capsys.readouterr().out
    assert _run_cli(_mm_argv(facade)) == 0
    ran = capsys.readouterr().out
    assert plan_lines(explained) == plan_lines(ran)

    store = MultiModelStore(facade, embedding=HashingEmbedding(dim=2))
    try:
        plan = store.explain("这句话", follower=SEED_USER, min_voteup=MIN_VOTEUP, k=K)
    finally:
        store.close()
    joined = "\n".join(plan_lines(explained))
    assert f"m = {plan.m_rows} 条" in joined
    assert f"n_live = {plan.n_live}" in joined
    assert f"关系先 {plan.relational_ms:.3f} ms" in joined
    assert f"向量先 {plan.vector_ms:.3f} ms" in joined
    assert f"翻转点 m* = {plan.crossover_rows:.0f} 行" in joined
    assert plan.reason in joined


def test_mm_hybrid_refuses_the_wrong_model(facade, monkeypatch, capsys):
    """库是 hash 建的、CLI 要 `--embedding bge` ⇒ **开库时报错**，不是给出噪声名次。

    打桩一个类名不同的假对象：真 `bge` 要加载数百 MB 权重，而这里被检的是**名字对不对**。
    退出码非 0 且 stderr 里有那句"不在同一个空间"——两样都断，因为"抛了但被吞掉"
    与"根本没抛"在只断其一的时候长得一样。
    """
    monkeypatch.setattr(cli_module, "_embedding", lambda kind: BgeEmbedding())
    code = _run_cli(_mm_argv(facade, "--embedding", "bge"))
    err = capsys.readouterr().err
    assert code != 0
    assert "不在同一个空间" in err


# ---------------------------------------------------------------- Task 18：维度按库记录的那个建


def test_the_public_dim_reader_says_what_the_library_records(tmp_path):
    """`MultiModelStore.vector_space_dim`：**第一条向量定的**那个数；一条都没有时是 `None`。

    为什么这个只读口是 Task 18 的一部分：在它之前，"这个库的向量空间多大"只有私有的
    `_committed.vector_dim` / `_current_dim()` 能读到，于是查询侧只有两条路——去抄一份
    `commit.json` 的格式知识（"同一件事两份状态"正是本线在治的病），或者自己猜一个维度
    （真库 128 维、CLI 猜 512 维，实测就死在那一格：G121 现象四）。

    三条断：
    * 没写过向量 ⇒ `None`（不是 0、也不是某个默认值：调用方要能分辨"库还没有向量空间"）；
    * 写过一条 3 维的 ⇒ **3**；
    * 接着写一条 4 维的 ⇒ 当场被拒，且那句错里带着库的维度（门面读到的数与写侧校验的
      数是同一个：两个读数要是不一样，"按库的维度建模型"与"写第一条向量时的校验"
      就会各说各话）。
    """
    path = tmp_path / "mm"
    store = MultiModelStore(path)
    store.create()
    try:
        assert store.vector_space_dim is None
    finally:
        store.close()

    store = MultiModelStore(path)
    try:
        store.put(EntityKey("answer", 1), row={"author_id": "u"}, vector=[1.0, 0.0, 0.0])
        assert store.vector_space_dim == 3
        with pytest.raises(ValueError, match="向量空间是 3 维"):
            store.put(EntityKey("answer", 2), row={"author_id": "u"}, vector=[1.0, 0.0, 0.0, 0.0])
    finally:
        store.close()


@pytest.fixture(scope="module", params=(128, 512))
def facade_at_dim(request, tmp_path_factory):
    """**同一批行、只有维度不同**的两个库（Task 18 判据 1 的前提）。

    与 `facade` 只差一处：`_load(store, dim=…)`——同一个 `_load`、同一批行与边，
    只有向量的维度不同（**不另立一套夹具**：两套夹具的差别会变成"这条路对、那条路错"
    这种谁都看不懂的红）。

    为什么非要有两个维度：只建一个的话，一个"永远按 `cli.HASH_DIM`（512）建模型"的实现
    照样全绿——而它正是这个缺陷本身（真库 128 维、CLI 512 维）。参数化夹具让判据 1
    的**两半各有一条读数**：128 那一半杀"恒按 HASH_DIM"，512 那一半杀"读成常量 128"。
    """
    dim = request.param
    path = tmp_path_factory.mktemp(f"mm_dim{dim}") / "mm"
    store = MultiModelStore(path)
    store.create(embedding_name="HashingEmbedding")
    _load(store, dim=dim)
    store.close()
    return path, dim


def test_mm_hybrid_queries_a_library_of_any_hash_dim(facade_at_dim, capsys):
    """**同一个库，不管它是 128 维还是 512 维建的，`--embedding hash` 都查得动**（判据 1）。

    `--embedding` 不敲（默认就是 hash）、也**不打桩**——CLI 只能去问库。断两样：
    * **退出码 0**：一个猜 `HASH_DIM = 512` 的实现在 128 维那个库上会死
      （"查询向量有 512 维，而这个库的向量空间是 128 维"）；
    * **真的给出 k 条、且都是关系候选**：只断退出码的话，一个"开了库、什么都不查"的
      实现也能过；候选那个集合是夹具口径（`CANDIDATES` 12 条），不是从这次输出反推的。

    第一条断言是**夹具前提**：这个库盘上记的 `vector_dim` 真的是这个维度——不然两个参数
    可能建出两个同维度的库，判据 1 就退化成"只测了一个维度"。
    """
    path, dim = facade_at_dim
    recorded = json.loads((path / "commit.json").read_text(encoding="utf-8"))["vector_dim"]
    assert recorded == dim, f"夹具前提：盘上记的是 {recorded} 维，不是 {dim} 维"

    assert _run_cli(_mm_argv(path)) == 0
    rows = [line for line in capsys.readouterr().out.splitlines() if "\t" in line]
    assert len(rows) == K, f"要 {K} 条，拿到 {len(rows)} 条"
    got = {line.split("\t")[1] for line in rows}
    assert got <= {str(1000 + i) for i in CANDIDATES}, f"返回了关系条件之外的 id：{got}"


@pytest.mark.parametrize("recorded", ["BgeEmbedding", None])
def test_the_bge_path_says_both_numbers_when_the_dim_does_not_match(
        tmp_path, monkeypatch, capsys, recorded):
    """`--embedding bge` 与库的向量空间不符 ⇒ 一句**带两个数**的错（Task 18 判据 2）。

    现场是"同一个类名、另一个变体"：库是用**这个名字**建的（`BgeEmbedding`），
    而这次给的模型自报另一个维度（真事：库是 `bge-base-zh` 768 维建的、CLI 的
    `bge-small-zh` 是 512 维）。**模型名那道闸对这种情况是瞎的**——名字一样，它放行；
    真正要报的是**维度**，而 `_query_vector` 那句"查询向量有 N 维"要等到查询时、
    且没说"是哪个模型"。

    所以断的是**两个数都在那一句里**：库的维度（2）与模型的维度（3）。
    只断"退出码非 0"的话，一个"名字对不上就报错"的实现也能过——那不是这一格。

    `recorded=None` 那一半（老库没记模型名）单独要一遍：那一档**模型名那道闸根本不参与**
    （`embedding_recorded is None` ⇒ 直接放行），维度这一格是它**唯一**的拦法。
    """
    path = tmp_path / "by_bge"
    store = MultiModelStore(path, embedding=BgeEmbedding())
    store.create(embedding_name=recorded)
    _load(store)                       # 2 维的向量，与假对象自报的 2 维一致
    store.close()

    # 查询时把这个模型自报的维度改大：**类名一个字没变**，变的只有"它是几维的"
    monkeypatch.setattr(BgeEmbedding, "dim", 3)
    monkeypatch.setattr(cli_module, "_embedding", lambda kind: BgeEmbedding())
    code = _run_cli(_mm_argv(path, "--embedding", "bge"))
    err = capsys.readouterr().err
    assert code != 0
    assert "这个库的向量空间是 2 维" in err, err
    assert "是 3 维" in err, err


# ---------------------------------------------------------------- `--query` 空着


def test_mm_hybrid_an_empty_query_is_a_usage_error_with_a_next_step(tmp_path, capsys) -> None:
    """**`--query` 空着 ⇒ 3，且这句话说的是"去填字"**（T-③）。

    现场是"模板铺好、字还没填"：`--query ''`（空串）与 `--query '   '`（只有空白）都会被
    发出去。改前实测（`_scratch/demo5k/mm`）：

    * `--query ''`   ⇒ **1** +「错误：text 必须是非空字符串，收到 str：''」
      ——那是**嵌入层对它自己那个参数**的说法，用户手里没有 `text` 这个东西；
    * `--query '   '` ⇒ **1** +「查询向量是**零向量**…」
      ——物理上正确，但它解释的是余弦相似度，不是"你要填查询词"。

    两句都是**安静地拒绝在一个离用户很远的层**：码是 1（兜底，与"库打不开"同一档），
    而这件事是**参数与契约不符** ⇒ 3（重试无用，去填字）。必填本身**不放宽**：
    没有查询词就没有名次，那是混合查询的定义。

    判据另一半点的是**顺序**：store 指到一个不存在的路径也照样退 3 —— 这句校验与库里
    的数据无关（`_check_args` 的同一条裁定）。同一组参数、只把查询词填上 ⇒ 退 1
    （库真的不存在），这条对照证明 3 不是把 1 藏起来。
    """
    missing = tmp_path / "没有这个库"
    for empty in ("", "   "):
        code = _run_cli(["mm-hybrid", "--store", str(missing),
                         "--follower", "u1", "--query", empty])
        err = capsys.readouterr().err
        assert code == 3, (empty, code, err)
        assert "填一句话再发" in err, err
        assert "查询词" in err, err
        assert "text 必须是非空字符串" not in err, (
            f"空查询不许再漏出嵌入层的参数名：{err}")

    # 对照：查询词填上之后，同一个不存在的库仍然是 1（参数这一档没有把库那一档盖掉）
    code = _run_cli(["mm-hybrid", "--store", str(missing),
                     "--follower", "u1", "--query", "内卷"])
    assert code == 1, code


# ---------------------------------------------------------------- 行载荷字节流


def test_iter_row_payloads_agrees_with_all_rows_row_by_row(tmp_path):
    """`iter_row_payloads()` 与 `all_rows()` **逐行对拍**——这是它唯一的正确性来源。

    同时钉四件事，缺一条都会让「先筛后解」变成一个没人核对的假设：

    1. **顺序**：行号序，与 `all_rows` 逐条相同；
    2. **墓碑行不出现**：同一身份写第二遍（旧行成为墓碑）与 `delete_many` 各现场
       造一个墓碑——旧载荷 `正文 4` / 被删的 `正文 9` 都不许混进流里；
    3. **载荷相等**：`json.loads(payload)` 与 `all_rows` 给出的那一行**整字典相等**
       （只比条数的话，值张冠李戴照样绿）；
    4. **不建段**：对一个还没有行段的 kind 取流 ⇒ 空流，且盘上**不出现**
       `<kind>.rows`（只读口不许有副作用；`all_rows` 那一支会建 0 字节空段）。
    """
    path = tmp_path / "mm"
    store = MultiModelStore(path)
    store.create()
    try:
        for i in range(12):
            store.put_row(EntityKey("answer", i),
                          {"body_text": f"正文 {i}", "voteup_count": i})
        # 两个墓碑：写第二遍（行 4 的旧版死掉）+ 真删一条（行 9）
        store.put_row(EntityKey("answer", 4),
                      {"body_text": "正文 4 第二版", "voteup_count": 99})
        store.delete_many([EntityKey("answer", 9)])

        pairs = store.all_rows("answer")
        streamed = list(store.iter_row_payloads("answer"))

        # ① 条数与顺序（与 `all_rows` 同一个行号序）
        assert len(streamed) == len(pairs) == 11, (len(streamed), len(pairs))
        rows = [json.loads(blob.decode("utf-8")) for _row_id, blob in streamed]
        assert rows == [row for _key, row in pairs], "两条路的行内容/顺序不一致"
        assert [str(row["src_id"]) for row in rows] == [
            str(key.src_id) for key, _row in pairs]

        # ② 墓碑行不出现（旧值与真删值都不在；4 号在的是第二版）
        bodies = [row["body_text"] for row in rows]
        assert "正文 4" not in bodies, "墓碑掉的旧版混进了字节流"
        assert "正文 9" not in bodies, "被删除的行混进了字节流"
        assert "正文 4 第二版" in bodies

        # ③ 不建段：`question` 在 schema 里但一行都没写过
        segment = path / "question.rows"
        assert not segment.exists(), "夹具前提：question 还没有行段"
        assert list(store.iter_row_payloads("question")) == []
        assert not segment.exists(), "iter_row_payloads 建出了一个空段（只读口有副作用）"
    finally:
        store.close()

