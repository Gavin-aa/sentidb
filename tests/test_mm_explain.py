"""`mm-explain` 的判据：解释的是**真实的**暴力扫计划，每个数字现算。

spec：`docs/superpowers/specs/migration/06-explain.md` §6 的 X-1..X-7。

## 这一组判据钉的是什么

* **X-1（主判据）**：输出里「库里活向量」== `mm-stats` 的 `vector_live`。
  红的样子：把数字写死成 616 ⇒ 换一个库就红；拿 `vector_rows`（物理行）冒充活行 ⇒
  夹具里有一行**死向量**（同一条回答换过一次向量），两个数当场不等。
* **X-2**：第一行明写「没有 ANN 索引」+「暴力扫」——这是本命令唯一允许解释的东西。
* **X-3**：`--kind answer` 的候选数 **< 全库候选数**，且 == 该 kind 的**活向量数**。
  独立口径是 `mm-vector -k 0 --kind answer` 打出来的「候选 N 条活向量」（那是**引擎**
  自己数的，不是 explain 数给 explain 的）。红的样子：拿 `live_rows(kind)`（活**行**）
  冒充活向量 ⇒ 夹具里有一条只有行、没有向量的回答，两个数差 1。
* **X-4**：`--workspace` 那句必须解释**顺序**（先取全库 top-k、再筛区内的，`D-54`）。
  红的样子：删掉「过滤在排序之后」。
* **X-5**：不给 `--run` ⇒ 输出里**没有** `ms` 数字、`--json` 里**没有** `elapsed_ms`
  这个键；给了才有，且那个值是数（真跑的实测，不是估算）。
* **X-6**：**只读** —— `head` 不变、`audit` 行数不变，连"懒建 0 字节 `<kind>.rows`"
  都没有（库目录**逐字节**不变，比只看 head 更狠）。
* **X-7**：空库 ⇒ 0 条候选、退出码 **0**（这是答案），并教下一步；维数**读不到就写
  「暂不显示」**，不许拿 512 / 384 冒充。

## 夹具为什么长这样（`D-84`）

正文是**多行的**，含一个 `--` 开头的行与一处空值（`updated_at=None` / `excerpt=None`），
查询文本就用这段正文（`--similar=<多行正文>`）：真实语料就是折行的，单行正文会把
"命令行里塞进换行"这条真实的失败路径整段蒙住。

## 恒真四形态（本文件一条都不许有）

①`assert code != 0`（命令根本没接上也绿）；②被回显污染的子串断言（断言一个连同输入
一起出现、或写在固定文案里的串）；③与实现同源的"同义反复"（拿模块里的常量去对模块的
输出）；④永远取不到的负控制。所以这里：**每条退出码都写死**、断言的是**夹具的真值**
（8 / 5 / 3 / 0）与**另一条命令的读数**，负控制都配一个"如果实现走错就会变"的读数。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

#: 夹具的向量维度（两个库**不同**：主库 6 维、另一个库 4 维 ⇒ 维数写死当场红）。
DIM = 6
OTHER_DIM = 4

#: `D-84`：正文**必须含换行**，且至少一条含 `--` 与一个空值。
BODY = "第一段正文\n-- 第二段的开头是两个破折号\n第三段（这一列的 update_at 是空值）"

TOKEN = f"{0x11:032x}"

#: 5 条回答带向量（`REPLACED` 那条**换过一次**⇒ 库里多一行死向量）。
ANSWER_VECTORS = {
    1001: [1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    1002: [0.8, 0.6, 0.0, 0.0, 0.0, 0.0],
    1003: [0.6, 0.8, 0.0, 0.0, 0.0, 0.0],
    1004: [0.0, 0.0, 1.0, 0.0, 0.0, 0.0],
    1005: [0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
}
REPLACED = 1005
#: 只有行、**没有向量**的一条回答（真库有这种：不可向量化的文本）⇒ 活行 6、活向量 5。
TEXTLESS = 1006
QUESTION = 3001
QUESTION_VECTOR = [0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
ARTICLE_VECTORS = {
    7001: [0.0, 1.0, 0.0, 0.0, 0.0, 0.0],
    7002: [1.0, 1.0, 0.0, 0.0, 0.0, 0.0],
}

#: 主库的读数（**夹具的真值**，不是实现的常量）：活向量 5+1+2、物理行 9、死行 1。
LIVE_VECTORS = 8
VECTOR_ROWS = 9
LIVE_VECTORS_ANSWER = 5
LIVE_ROWS_ANSWER = 6

#: 另一个库：4 维、2 条 answer + 1 条 question = 3 条活向量（X-1 的"换个库就变"）。
OTHER_VECTORS = {
    ("answer", 9001): [1.0, 0.0, 0.0, 0.0],
    ("answer", 9002): [0.0, 1.0, 0.0, 0.0],
    ("question", 9003): [0.0, 0.0, 1.0, 0.0],
}
OTHER_LIVE_VECTORS = 3

#: X-4 的区名（与 spec §4 的样张同名，但**成员数是现算的**）。
WORKSPACE = "真实样本"


# ---------------------------------------------------------------- 夹具


def _answer_row(src_id: int, **overrides) -> dict:
    row = {"author_id": TOKEN, "question_id": QUESTION, "body_text": BODY,
           "voteup_count": 1, "comment_count": 0, "created_at": src_id,
           "updated_at": None, "excerpt": None}
    row.update(overrides)
    return row


def _make_store(path) -> Path:
    """真的小多模型库：5 条带向量的 answer + 1 条只有行的 answer + 1 条 question +
    2 条 article；`REPLACED` 那条再写一次 ⇒ 库里留下一行**死向量**。"""
    store = loader.create_multimodel_store(path)          # **不记模型**（老库那一格）
    for src_id, vector in ANSWER_VECTORS.items():
        store.put(EntityKey("answer", src_id), row=_answer_row(src_id), vector=list(vector))
    store.put_row(EntityKey("answer", TEXTLESS),
                  _answer_row(TEXTLESS, body_text=None, voteup_count=None))
    store.put(EntityKey("question", QUESTION),
              row={"title": "问题 3001", "created_at": 1, "updated_at": None},
              vector=list(QUESTION_VECTOR))
    for src_id, vector in ARTICLE_VECTORS.items():
        store.put(EntityKey("article", src_id),
                  row={"author_id": TOKEN, "title": f"文章 {src_id}", "excerpt": None,
                       "created_at": src_id, "updated_at": None, "voteup_count": None},
                  vector=list(vector))
    # 同一条回答换一条向量 ⇒ 旧行进 `vector_dead.log`（活行不变、物理行 +1）。
    store.put(EntityKey("answer", REPLACED), row=_answer_row(REPLACED, voteup_count=9),
              vector=[0.0, 0.0, 0.0, 0.0, 1.0, 1.0])
    store.close()
    return Path(path)


def _make_other_store(path) -> Path:
    """4 维、记了模型（`HashingEmbedding`）的另一个库：用来钉"数字跟着库变"。"""
    store = loader.create_multimodel_store(
        path, embedding=HashingEmbedding(dim=OTHER_DIM))
    for (kind, src_id), vector in OTHER_VECTORS.items():
        row = ({"title": f"问题 {src_id}", "created_at": 1, "updated_at": None}
               if kind == "question" else _answer_row(src_id))
        store.put(EntityKey(kind, src_id), row=row, vector=list(vector))
    store.close()
    return Path(path)


def _make_empty_store(path) -> Path:
    """**空库**：schema 建好、一条向量都没有（X-7；`vector_space_dim is None`）。"""
    loader.create_multimodel_store(path).close()
    return Path(path)


class Env:
    """一个 `app.db`（explainer = admin）+ 一个多模型库 + 一个 CLI 跑法。"""

    def __init__(self, app_db, principal, store, cli) -> None:
        self.app_db = app_db
        self.principal = principal
        self.store = store
        self.cli = cli

    # ---- 跑命令 ----
    def explain(self, *argv: str):
        return self.cli("mm-explain", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def explain_json(self, *argv: str) -> dict:
        code, out, err = self.explain("--json", *argv)
        assert code == 0, (out, err)
        return json.loads(out)                     # 整体可解析 ⇒ `--json` 只有 JSON

    def stats(self) -> dict:
        code, out, err = self.cli("mm-stats", "--store", str(self.store),
                                  "--app-db", str(self.app_db), "--json")
        assert code == 0, (out, err)
        return json.loads(out)

    def vector(self, *argv: str):
        """`mm-vector` 的读数（**引擎**自己数的候选数，X-3 的独立口径）。"""
        return self.cli("mm-vector", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    def workspace(self, *argv: str):
        return self.cli("mm-workspace", "--store", str(self.store),
                        "--app-db", str(self.app_db), *argv)

    # ---- 只读读数 ----
    def head(self) -> int:
        handle = MultiModelStore(str(self.store), recover="report")
        try:
            return int(handle.head)
        finally:
            handle.close()

    def live_rows(self, kind: str) -> int:
        handle = MultiModelStore(str(self.store), recover="report")
        try:
            return int(handle.live_rows(kind))
        finally:
            handle.close()

    def files(self) -> list[tuple[str, int, int]]:
        """库目录里每个文件的名字 / 字节数 / mtime：**懒建段**在这张表里藏不住。"""
        return sorted((str(path.relative_to(self.store)), path.stat().st_size,
                       path.stat().st_mtime_ns)
                      for path in self.store.rglob("*") if path.is_file())

    def audit_rows(self) -> int:
        conn = appdb.connect(self.app_db)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        finally:
            conn.close()

    # ---- 工作区 ----
    def create_workspace(self, name: str) -> str:
        code, out, err = self.workspace("--create", name)
        assert code == 0, (out, err)
        found = re.search(r"ws_[0-9a-f]{8}", out)
        assert found is not None, out
        return found.group(0)

    def ws_add(self, kind: str, src_id: str, ws_id: str) -> None:
        code, out, err = self.cli("mm-ws-add", kind, src_id, "--workspace", ws_id,
                                  "--store", str(self.store),
                                  "--app-db", str(self.app_db))
        assert code == 0, (out, err)


@pytest.fixture
def cli(capsys, monkeypatch):
    """CLI 跑法：返回 `(code, stdout, stderr)`（`mm-*` 的门要求先登录）。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


def _login(app_db, store, cli) -> int:
    """引导第一个 admin 并**真的**写一份凭据（身份规则是"恰好一个有效 session"）。"""
    code, out, err = cli("mm-account", "--app-db", str(app_db),
                         "--init", "explainer", "--password", "pw-explain")
    assert code == 0, (out, err)
    handle = appdb.connect(app_db)
    try:
        principal = int(handle.execute("SELECT id FROM principal").fetchone()[0])
    finally:
        handle.close()
    appdb.write_session(app_db, principal, store=str(store))
    return principal


def _make_env(tmp_path, cli, *, name: str = "store", builder=None) -> Env:
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    app_db = root / "appdata" / "app.db"
    store = (builder or _make_store)(root / "store")
    principal = _login(app_db, store, cli)
    return Env(app_db=app_db, principal=principal, store=store, cli=cli)


@pytest.fixture
def env(tmp_path, cli) -> Env:
    return _make_env(tmp_path, cli)


@pytest.fixture
def other_env(tmp_path, cli) -> Env:
    return _make_env(tmp_path, cli, name="other", builder=_make_other_store)


# ---------------------------------------------------------------- 输出解析


def _value_after(out: str, label: str) -> str:
    """`  标签      值` → 值。按**标签前缀**取，不按空格数猜（对齐是给人看的）。"""
    for line in out.splitlines():
        if line.startswith("  ") and line[2:].startswith(label):
            return line[2 + len(label):].strip()
    raise AssertionError(f"输出里没有「{label}」那一行：\n{out}")


def _count_of(out: str, label: str) -> int:
    """那一行里**第一个** `N 条` 的 N（「库里活向量 8 条」「只在 answer 里找 ⇒ 5 条」）。"""
    found = re.search(r"([\d,]+) 条", _value_after(out, label))
    assert found is not None, _value_after(out, label)
    return int(found.group(1).replace(",", ""))


def _comparisons(out: str) -> tuple[int, int, int]:
    """「比较次数 5 × 6 = 30 次浮点乘加」→ `(候选, 维数, 乘积)`。"""
    value = _value_after(out, "比较次数")
    found = re.match(r"([\d,]+) × ([\d,]+) = ([\d,]+) 次浮点乘加", value)
    assert found is not None, value
    return tuple(int(part.replace(",", "")) for part in found.groups())


def _options(name: str) -> set[str]:
    """注册表里某条子命令的参数名（与 `tests/test_cli.py` 的 `_options` 同一口径）。"""
    from sentidb import cli as cli_module

    parser = cli_module._build_parser()
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            return {option for item in action.choices[name]._actions
                    for option in item.option_strings}
    raise AssertionError("parser 里没有子命令注册表")


# ---------------------------------------------------------------- X-1（主判据）


def test_x1_the_candidate_count_equals_mm_stats_live_vectors(env, other_env):
    """**X-1**：「库里活向量」== `mm-stats --json` 的 `vector_live`，换一个库它就变。

    红的样子：写死一个数（616）⇒ 换库那一半红；拿 `vector_rows`（物理行）冒充活行 ⇒
    主库这一半红（夹具里有一行死向量：9 行物理、8 行活）。
    """
    code, out, err = env.explain("--similar", "地震", "-k", "3")
    assert code == 0, (out, err)
    assert _count_of(out, "库里活向量") == env.stats()["vector_live"] == LIVE_VECTORS

    # 负控制①：物理行**不是**活行（换过一次向量 ⇒ 一行记死）⇒ 两个数不等，互换就红。
    assert env.stats()["vector_rows"] == VECTOR_ROWS
    assert env.stats()["vector_live"] != env.stats()["vector_rows"]

    # 负控制②：换一个库，同一个字段换成 3（写死数字的实现当场红）。
    code, out, err = other_env.explain("--similar", "地震", "-k", "3")
    assert code == 0, (out, err)
    assert _count_of(out, "库里活向量") == other_env.stats()["vector_live"] == OTHER_LIVE_VECTORS
    assert OTHER_LIVE_VECTORS != LIVE_VECTORS


def test_the_workload_is_candidates_times_dimension(env):
    """工作量那一行是**现算的乘积**（候选 × 维数），不是抄来的常数。"""
    code, out, err = env.explain("--similar", "地震")
    assert code == 0, (out, err)
    candidates, dim, product = _comparisons(out)
    assert (candidates, dim) == (LIVE_VECTORS, DIM)
    assert product == LIVE_VECTORS * DIM == 48


def test_the_dimension_and_its_source_come_from_the_library(env, other_env):
    """维数从库里读，**连"它是谁记的"一起说**：老库 / 记了模型的库两格各一条。

    红的样子：写死 `384（库记录的是 hash(384)）`（spec 样张里的数）⇒ 两个库都红。
    """
    code, out, err = env.explain("--similar", "地震")
    assert code == 0, (out, err)
    assert f"{DIM}（库没记录模型（老库）：维度取自第一条向量）" in out, out

    code, out, err = other_env.explain("--similar", "地震")
    assert code == 0, (out, err)
    assert f"{OTHER_DIM}（库记录的是 hash({OTHER_DIM})）" in out, out


# ---------------------------------------------------------------- X-2


def test_x2_the_first_line_says_no_ann_index_this_is_a_brute_scan(env):
    """**X-2**：输出的**第一行**就是「没有 ANN 索引」+「暴力扫」（红线，不是脚注）。

    红的样子：删掉那一行、或把它挪到末尾。
    """
    code, out, err = env.explain("--similar", "地震")
    assert code == 0, (out, err)
    first = out.splitlines()[0]
    assert "没有 ANN 索引" in first, out
    assert "暴力扫" in first, out
    assert first.strip() != ""
    # 它不只是文案：整份输出里**没有**任何 ANN 的计划词（没有的东西不许编）。
    for word in ("nlist", "nprobe", "ivf", "recall_target", "recall"):
        assert word not in out.lower(), (word, out)


# ---------------------------------------------------------------- X-3


def test_x3_the_kind_filter_really_narrows_the_candidates(env):
    """**X-3**：`--kind answer` 的候选数 **< 全库**，且 == 该 kind 的**活向量数**。

    独立口径：`mm-vector -k 0 --kind answer` 打的是**引擎**数出来的候选数。
    红的样子：忽略 `--kind`（两个数相等）；拿 `live_rows`（活**行**）冒充活向量
    ⇒ 夹具里有一条没有向量的回答，两个数差 1。
    """
    full = env.explain_json("--similar", "地震")
    answer = env.explain_json("--similar", "地震", "--kind", "answer")
    assert full["candidates"]["live_vectors"] == LIVE_VECTORS
    assert answer["candidates"]["after_kind"] == LIVE_VECTORS_ANSWER
    assert answer["candidates"]["after_kind"] < full["candidates"]["live_vectors"]

    # 引擎自己的读数（不是 explain 数给 explain 的）。
    code, out, err = env.vector("--vector", "1,0,0,0,0,0", "-k", "0", "--kind", "answer")
    assert code == 0, (out, err)
    assert f"候选 {LIVE_VECTORS_ANSWER} 条活向量" in out, out

    # 负控制：`answer` 的**活行**是 6（有一条只有行、没有向量）⇒ 拿行数冒充就红。
    assert env.live_rows("answer") == LIVE_ROWS_ANSWER
    assert LIVE_ROWS_ANSWER != LIVE_VECTORS_ANSWER

    # 人读形态的那一行也要是 5（两条出口共用同一份读数，不是各算一遍）。
    code, out, err = env.explain("--similar", "地震", "--kind", "answer")
    assert code == 0, (out, err)
    assert _count_of(out, "类型过滤") == LIVE_VECTORS_ANSWER


# ---------------------------------------------------------------- X-4


def test_x4_the_workspace_filter_order_is_explained(env):
    """**X-4**：区过滤那句必须解释**顺序**（先取全库 top-k、再筛区内的，`D-54`）。

    红的样子：删掉「过滤在排序之后」；或者把区内的条数算成"结果条数"（那不是计划，
    是结果，而结果数取决于 k）。
    """
    ws_id = env.create_workspace(WORKSPACE)
    env.ws_add("answer", "1001", ws_id)
    env.ws_add("answer", "1002", ws_id)

    code, out, err = env.explain("--similar", "地震", "--kind", "answer",
                                 "--workspace", ws_id, "-k", "10")
    assert code == 0, (out, err)
    # 钉**区过滤那一行**：整份输出里别处也有这句话（下一步那句），只断言"输出含"会让
    # 这一格被另一行污染（那条红是假的）。
    region = _value_after(out, "区过滤")
    assert "过滤在排序之后" in region, region
    assert "先取全库前 k，再筛区内的" in region, region
    assert f"「{WORKSPACE}」⇒ 2 条" in region, region
    assert _count_of(out, "区过滤") == 2

    # 机制读数：k=1 时区内 2 条候选也换不来 1 条结果（全库第一名在区外）⇒ 名额被区外占走。
    payload = env.explain_json("--similar", _fmt(ANSWER_VECTORS[1003]), "--kind", "answer",
                               "--workspace", ws_id, "-k", "1", "--run")
    assert payload["candidates"]["in_workspace"] == 2
    assert payload["hits_unfiltered"] == 1
    assert payload["hits"] == 0, payload

    # 人读那一侧也把"名额被谁占走"说出来（spec §2 的第三个问题）。
    code, out, err = env.explain("--similar", _fmt(ANSWER_VECTORS[1003]), "--kind", "answer",
                                 "--workspace", ws_id, "-k", "1", "--run")
    assert code == 0, (out, err)
    assert "区外占用" in out, out
    assert "被区外成员占掉了" in out, out


def test_the_region_without_members_teaches_its_own_next_step(env):
    """区里没有候选 ⇒ 0 条、退出码 0，并**换一句话**教下一步（不是"库里没有向量"）。"""
    ws_id = env.create_workspace("空区")
    code, out, err = env.explain("--similar", "地震", "--workspace", ws_id)
    assert code == 0, (out, err)
    assert _count_of(out, "区过滤") == 0
    assert "里没有候选" in out, out
    assert "这个库里还没有向量" not in out, out


# ---------------------------------------------------------------- X-5


def test_x5_no_timing_without_run(env):
    """**X-5 的一半**：不给 `--run` ⇒ 输出里**没有** `ms` 数字、JSON 里没有那个键。

    红的样子：无论跑不跑都打一行「约 0 ms」（估算就是写死的表）。
    """
    code, out, err = env.explain("--similar", "地震")
    assert code == 0, (out, err)
    assert re.search(r"\d+(?:\.\d+)?\s*ms", out) is None, out
    assert "实测" not in out, out

    payload = env.explain_json("--similar", "地震")
    assert "elapsed_ms" not in payload, payload
    assert "scored" not in payload, payload        # 没跑就没有"引擎读数"


def test_x5b_timing_appears_only_when_it_really_ran(env):
    """**X-5 的另一半**：给了 `--run` ⇒ 有实测耗时，且 `--json.elapsed_ms` 是**数**。"""
    code, out, err = env.explain("--similar", "地震", "--run")
    assert code == 0, (out, err)
    assert re.search(r"约 \d+(?:\.\d+)? ms", out), out

    payload = env.explain_json("--similar", "地震", "--run")
    elapsed = payload["elapsed_ms"]
    assert isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool), payload
    assert elapsed >= 0.0, payload


def test_the_plan_is_the_plan_the_run_executes(env):
    """计划与执行**是同一个数**：`--run` 时引擎报的打分条数 == 计划的候选数。

    红的样子：解释器自己按 `live_rows` 数一遍（6），而执行器只打 5 条 ⇒ 两个数不等，
    而这条命令的全部价值就是"解释器说的 == 执行器做的"。
    """
    payload = env.explain_json("--similar", "地震", "--kind", "answer", "--run", "-k", "3")
    assert payload["scored"] == payload["candidates"]["compared"] == LIVE_VECTORS_ANSWER
    assert payload["hits"] == 3, payload


# ---------------------------------------------------------------- X-6


def test_x6_it_is_read_only(env):
    """**X-6**：`head` 不变、`audit` 行数不变，**库目录里的每个字节也不变**。

    红的样子：顺手写审计 / 建段（report 模式掉了就会懒建 0 字节 `<kind>.rows`）⇒ 指纹变。
    """
    head_before = env.head()
    audit_before = env.audit_rows()
    files_before = env.files()

    code, out, err = env.explain("--similar", "地震", "--kind", "answer",
                                 "--run", "-k", "2")
    assert code == 0, (out, err)

    assert env.files() == files_before, env.files()
    assert env.head() == head_before
    assert env.audit_rows() == audit_before

    # 正控制：这条命令确实读到了东西（不是"什么都没跑也算只读"），而且**打出来的 head
    # 就是库里那个 head**（输出里的读数指得回来源，不是印一个常数）。
    assert _count_of(out, "库里活向量") == LIVE_VECTORS
    assert f"（head {head_before}）" in out, out


# ---------------------------------------------------------------- X-7


def test_x7_an_empty_store_is_zero_and_teaches_the_next_step(tmp_path, cli):
    """**X-7**：空库 ⇒ **0 条候选、退出码 0**（这是答案），并教下一步。

    同时钉"读不到就不许编"：维数是 `暂不显示`——**没有** 512 / 384 / 任何默认维度。
    红的样子：把 0 条候选当错误退 1；或者拿 `HASH_DIM` 冒充库的维度。
    """
    env = _make_env(tmp_path, cli, name="empty", builder=_make_empty_store)
    code, out, err = env.explain("--similar", "地震")
    assert code == 0, (out, err)
    assert "库里活向量 0 条" in out, out
    assert "暂不显示" in out, out
    assert "还没有向量" in out, out
    assert "mm-corpus-add" in out, out           # 教下一步：先灌语料
    assert re.search(r"\b(512|384|768|1024)\b", out) is None, out
    assert _comparisons_or_zero(out) == 0

    # `--kind` 那一格同样是 0 而不是错误（kind 是 schema 里的一类，只是还没有向量）。
    code, out, err = env.explain("--similar", "地震", "--kind", "answer")
    assert code == 0, (out, err)
    assert _count_of(out, "类型过滤") == 0


def test_a_kind_without_vectors_is_zero_not_an_error(env):
    """空 kind（`comment` 一类一条都没有）⇒ 0 条 + 它自己的下一步，**不是**错误。"""
    code, out, err = env.explain("--similar", "地震", "--kind", "comment")
    assert code == 0, (out, err)
    assert _count_of(out, "库里活向量") == LIVE_VECTORS    # 库里有向量
    assert _count_of(out, "类型过滤") == 0                 # 这一类里没有
    assert "换一个 --kind" in out, out
    assert "这个库里还没有向量" not in out, out            # 不能把两件事混成一句


# ---------------------------------------------------------------- 退出码 3


def test_usage_errors_are_three_and_say_what_to_do(env):
    """`--similar`/`--vector` 都给或都不给、维度不符、kind 不存在、`-k` 负数 ⇒ **3**。

    红的样子：任一格退 1（"去改数据"被读成"你写错了"）或退 0（静默猜一个来源）。
    """
    vector = _fmt(ANSWER_VECTORS[1001])

    code, out, err = env.explain()
    assert code == 3, (out, err)
    assert "恰好给一个" in err, err

    code, out, err = env.explain("--similar", "地震", "--vector", vector)
    assert code == 3, (out, err)
    assert "恰好给一个" in err, err

    code, out, err = env.explain("--vector", "0.1,0.2")
    assert code == 3, (out, err)
    assert "2 维" in err and f"{DIM} 维" in err, err

    code, out, err = env.explain("--similar", "地震", "--kind", "nosuchkind")
    assert code == 3, (out, err)
    assert "nosuchkind" in err and "answer" in err, err

    code, out, err = env.explain("--similar", "地震", "-k", "-1")
    assert code == 3, (out, err)
    assert "-k" in err, err

    # 缺 `--store`：argparse 拒收（`SystemExit(2)`）⇒ 分派层按用法错误落 3，不抛异常。
    code, out, err = env.cli("mm-explain", "--similar", "地震")
    assert code == 3, (out, err)


def test_the_open_failures_keep_their_own_codes(tmp_path, cli):
    """开库那三档**原样透传**：1 路径不存在 / 4 盘上字节坏了 / 5 版本不认识。

    `cli._report_error` 是唯一的"异常 → 退出码"映射处，本命令**不另立一套**：把 4/5 收成
    1 就等于把"报修 / 重建"读成"去改参数"，把 1 收成 3 就等于把"库被移走了"读成"你写错了"。
    红的样子：handler 自己 `except ValueError: return 3`。
    """
    app_db = tmp_path / "appdata" / "app.db"
    missing = tmp_path / "nope"
    principal = _login(app_db, missing, cli)          # 登录只算 store_id，不要求目录存在

    code, out, err = cli("mm-explain", "--store", str(missing),
                         "--app-db", str(app_db), "--similar", "地震")
    assert code == 1, (out, err)
    assert "store 不存在" in err, err

    broken = _make_store(tmp_path / "broken")
    manifest = broken / "commit.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["lengths"]["commits.log"] = 0             # head > 0 而 commits.log 一条都没有
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    appdb.write_session(app_db, principal, store=str(broken))
    code, out, err = cli("mm-explain", "--store", str(broken),
                         "--app-db", str(app_db), "--similar", "地震")
    assert code == 4, (out, err)
    assert "库损坏" in err, err

    future = tmp_path / "future"
    future.mkdir()
    (future / "commit.json").write_text('{"version": 999, "lengths": {}}', encoding="utf-8")
    appdb.write_session(app_db, principal, store=str(future))
    code, out, err = cli("mm-explain", "--store", str(future),
                         "--app-db", str(app_db), "--similar", "地震")
    assert code == 5, (out, err)
    assert "版本" in err, err


# ---------------------------------------------------------------- 接口与形态


def test_it_is_registered_with_a_store_but_no_embedding_and_no_data_dir():
    """参数表：有 `--store` / `--app-db` / 七个旋钮，**没有** `--embedding` / `--data-dir`。

    `--embedding` 缺席是设计：模型只能**按库记录的那个**建（换模型就是换向量空间）。
    """
    options = _options("mm-explain")
    assert {"--store", "--app-db", "--similar", "--vector", "--kind", "--workspace",
            "-k", "--run", "--json"} <= options
    assert "--embedding" not in options
    assert "--data-dir" not in options


def test_json_is_one_parseable_line_that_says_brute_force(env):
    """`--json` ⇒ **只有**一行 JSON（`json.loads(stdout)` 整体可解析），且在 JSON 里
    也明写"没有 ANN 索引 / 暴力扫"（脚本那条路同样要拿到这个结论）。"""
    code, out, err = env.explain("--similar", "地震", "--json")
    assert code == 0, (out, err)
    assert out.lstrip().startswith("{"), out
    assert out.count("\n") == 1, out
    payload = json.loads(out)
    assert payload["ann_index"] is False
    assert payload["scan"] == "brute_force"
    assert payload["filter_order_note"] == "过滤在排序之后"
    assert payload["dimension"] == DIM
    assert payload["candidates"]["live_vectors"] == LIVE_VECTORS


def test_the_query_text_may_be_multiline_and_start_lines_with_dashes(env):
    """`D-84`：正文是**多行**的、有一行以 `--` 开头、还有空值列 ⇒ 查询文本就用它。

    红的样子：把 `--similar` 的文本当单行处理（折行后被截断、或整条命令被 argparse
    当成选项）⇒ 退 2/3，或候选数变成别的 kind 的数。
    """
    code, out, err = env.explain(f"--similar={BODY}", "--kind", "answer")
    assert code == 0, (out, err)
    assert _count_of(out, "类型过滤") == LIVE_VECTORS_ANSWER
    # 输出**不回显**查询正文：多行正文会把这张脸撑断（要正文请去看 `mm-vector`）。
    assert BODY not in out, out
    assert "\n-- 第二段" not in out, out


# ---------------------------------------------------------------- 小工具


def _fmt(vector) -> str:
    return ",".join(f"{component:g}" for component in vector)


def _comparisons_or_zero(out: str) -> int:
    """空库那一格的"比较次数"是**没有**（不是 0×512）；这里取"有多少次乘加"。"""
    value = _value_after(out, "比较次数")
    assert "暂不显示" in value, value
    return 0
