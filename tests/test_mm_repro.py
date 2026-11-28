"""`mm-repro` 的判据（R1–R14）。spec: `docs/superpowers/specs/research/06-repro.md`

## 这一组钉的是什么

可复现的价值不在"命令能跑"，在**三档结论分得开**：

* 相同（0）—— 已提交字节逐字节相同、结果逐字相同，**而且**上面那两样都是被证出来的；
* 不同（1）—— 报的是**状态 → 方法 → 结果**里的**第一处**不同（顺序反了会把人引到错处）；
* 不可比（3）—— 缺一格读数就是缺，**不许**退 0（"没证据"不等于"通过"）。

外加四条纪律各一条判据：`store_id` 不参与判定（换目录仍 0）、`--check` 一个字节都不写
（连孤儿尾巴都不截）、`--stamp` 不许静默覆盖、认不出来的档案格式退 5。

## 夹具覆盖真库的难点（`D-84`）

正文是**多行**的、含 `--`、还有一条**空串**（`""` 是"这一列没有值"，不是"有一个空串"）。
单行/非空夹具会让"按行切正文""空值算有值"这类错静默绿——这里正文原样进 CSV、原样回读。

## 每条判据红的样子（实现被改坏时）

| 判据 | 红的样子 |
|---|---|
| R1 | 永远退 1 或永远退 3 的实现 ⇒ 拿不到 `结论：相同` |
| R2 | 先比结果再比状态 ⇒ `first_mismatch` 变成 `result.digest`，文本首行不是状态 |
| R3 | 只有 `state_tag` 也判"相同" ⇒ 档案缺 `state_digest` 时退 0 |
| R4 | 把 `store_id` 纳入判定 ⇒ 换目录之后退 1 |
| R5 | `result.digest` 用全精度算 ⇒ 改第 5 位小数就红；永远 0 ⇒ 改第 4 位不红 |
| R6 | 不校验 `schema` 版本 ⇒ `sentidb.study/2` 被当 1 号读 |
| R7 | `--check` 用缺省 `recover` ⇒ 孤儿尾巴被截、`LOCK` 被写 |
| R8 | `--stamp` 直接 `open("w")` ⇒ 已存在的档案被清空 |
| R9 | 两个模式都给 / 都不给 ⇒ 不退 3（argparse 归一那条路） |
| R10 | 老库（模型未记录）+ 查询文本也判"相同" ⇒ 缺读数退 0 |
| R11 | `--embedding-side` 覆盖不打印 ⇒ 抬头里看不到覆盖值与库声明 |
| R12 | 查询文本不记编码侧 ⇒ `method.embedding.side` / `query_text` 缺失 |
| R13 | 读命令写审计 ⇒ `audit` 行数变了 |
| R14 | 档案里的方法被改一个字节也判"相同" ⇒ `method_digest` 自洽检查不存在 |

**R2 是三条判据，不是一条**（审查 M9 的教训：夹具只动一边时，"顺序"根本不是变量）：

* `test_r2_one_byte_in_the_library_reports_the_state_level_first` —— 只动库；
* `test_r2_the_state_level_still_wins_when_the_artifact_differs_too` —— **库与产出物都动**
  （先自证"只动产出物时第一处不同是结果"，再断言两边都动时状态优先）；
* `test_r2_a_method_only_difference_is_reported_at_the_method_level` —— 库与产出物都不动，
  只动方法（`--embedding-side`），第一处不同必须落在方法层；
* `test_a_different_code_commit_is_a_method_level_difference` —— `code` 段真的参与判定
  （M6 把它整段删掉时 24 条全绿）；顺带钉"状态优先于方法"。
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

import sentidb.cli as cli_module
import sentidb.mmcmd.repro as repro_module
from sentidb import appdb
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader
from sentidb.state_digest import (CONTENT_DIGEST_ALGO, STATE_TAG_ALGO,
                                  content_readout, state_tag)

DIM = 4
AUTHOR_A = "a" * 32
AUTHOR_B = "b" * 32
#: **多行**正文且含 `--`：真库的正文就是这种形状（D-84）。
BODY_MULTILINE = "第一行\n第二行 -- 两个短横\n第三行"
#: 空正文：`""` 是"这一列没有值"。
BODY_EMPTY = ""

ANSWER_ONE = EntityKey("answer", "101")
ANSWER_TWO = EntityKey("answer", "102")

#: C1 的五行的前缀（**按顺序**；第 4 行是既有那行，前缀一个字不改）。
HEADER_LINES = ("# 库身份：", "# 提交点：", "# 状态标记：", "# 库记录: embedding=",
                "# 方法指纹：")

CSV_HEADER = "score,src_id,body_text"


# ---------------------------------------------------------------- 夹具


class StubEmbedding:
    """一个**有身份**的模型：`model_name` / `dim` / `embed_query` 都实现。

    `query_side` 由 `embedding_identity()` 按 **`embed_query` 可调用**判定（loader.py:509），
    所以这里实现了它 ⇒ 库声明 `query`。`model_name` 是"模型身份"那一格（类名不是身份，
    06 的 X4）——判据 R10 用的正是"有类名、没有模型名"的老库形状。
    """

    model_name = "stub/model-v1"
    query_instruction = None

    def __init__(self, dim: int = DIM) -> None:
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        matrix = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for index, char in enumerate(text):
                matrix[row, (index + ord(char)) % self.dim] += 1.0
            norm = float(np.linalg.norm(matrix[row])) or 1.0
            matrix[row] /= norm
        return matrix

    def embed_query(self, texts: list[str]) -> np.ndarray:
        return self.embed(texts)


class DocSideEmbedding(StubEmbedding):
    """只实现**文档侧**的模型 ⇒ `embedding_identity()` 记 `query_side="document"`。

    `embed_query = None` 就是"没有这一侧"：`callable(None)` 为假，`embed_queries()` 会回退
    到 `embed`（`embedding/base.py:41`）——所以这个夹具同时是"对称模型"的形状。
    """

    model_name = "stub/doc-only"

    embed_query = None                                    # type: ignore[assignment]


def _library(path, *, embedding=StubEmbedding(), rows: bool = True) -> Path:
    """建一个真库并放两条 answer（多行正文 / 空正文）+ 一个 user。

    `embedding=None` ⇒ **老库形状**：`schema.json` 里没有 `embedding` 段（`create()` 的
    `embedding_recorded is None` 分支），六格全读成"未记录"。
    """
    path = Path(path)
    loader.create_multimodel_store(path, embedding=embedding).close()
    if rows:
        store = MultiModelStore(str(path))
        try:
            store.put_row(ANSWER_ONE, {"author_id": AUTHOR_A, "body_text": BODY_MULTILINE,
                                       "voteup_count": 5, "created_at": 1, "updated_at": 1})
            store.put_row(ANSWER_TWO, {"author_id": AUTHOR_B, "body_text": BODY_EMPTY,
                                       "voteup_count": 0, "created_at": 2, "updated_at": 2})
            store.put_row(EntityKey("user", AUTHOR_A),
                          {"answer_count": 2, "follower_count": 1})
        finally:
            store.close()
    return path


def _artifact(path, *, scores=("0.472810", "0.423000"), header: str = CSV_HEADER) -> Path:
    """写一份 CSV 产出物（带 C9 的三行 `#` 抬头注释）。

    `scores` 特意给到 **6 位小数**：判据 R5 要能改"第 5 位"（4 位打印精度下不算）与
    "第 4 位"（算）。正文按真库的形状：多行 + `--` + 一条空串。
    """
    path = Path(path)
    body_one = BODY_MULTILINE.replace('"', '""')
    text = ("# 状态标记：state_tag 0000000000000000（夹具的抬头注释，读的时候跳过）\n"
            "# 状态指纹：state_digest 0000000000000000（夹具）\n"
            "# 方法指纹：method_digest 0000000000000000（夹具）\n"
            f"{header}\n"
            f"{scores[0]},101,\"{body_one}\"\n"
            f"{scores[1]},102,\"\"\n")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return path


def _copy_with_one_byte_changed(library, target: Path) -> Path:
    """`library` 拷到 `target`，在 `answer.rows` 里**同长度**改一个字节（06 的 E5 形状）。

    改的是行段里那条多行正文的 `-`→`=`：文件长度、行数、JSON 合法性、UTF-8 全不变
    （与既有 R2 同一个手法）。所以变的是 `state_digest`，`state_tag` 一个字节都不动。
    """
    target.mkdir()
    shutil.copytree(library, target, dirs_exist_ok=True)
    rows = target / "answer.rows"
    data = bytearray(rows.read_bytes())
    needle = json.dumps(BODY_MULTILINE, ensure_ascii=False)[1:-1].encode("utf-8")
    prefix = json.dumps("第一行\n第二行 ", ensure_ascii=False)[1:-1].encode("utf-8")
    offset = data.index(needle) + len(prefix)
    assert data[offset] == ord("-"), "夹具失效：要改的那一格不是 `-`"
    data[offset] = ord("=")
    rows.write_bytes(bytes(data))
    return target


def _file_states(path) -> set:
    """`(名字, 大小, mtime_ns)` 的集合——"一个字节都没写"要比这个，不是比"代码里没写"。"""
    return {(item.name, item.stat().st_size, item.stat().st_mtime_ns)
            for item in Path(path).iterdir() if item.is_file()}


def _audit_rows(app_db) -> int:
    connection = appdb.connect(app_db)
    try:
        return int(connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
    finally:
        connection.close()


def _manifest_json(artifact) -> dict:
    return json.loads(Path(str(artifact) + ".manifest.json").read_text(encoding="utf-8"))


def _write_manifest(artifact, payload: dict) -> Path:
    path = Path(str(artifact) + ".manifest.json")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


class Env:
    """一个真的 `app.db`（一个 admin）+ 一个登录口 + 一个 `run()`。"""

    def __init__(self, tmp_path, capsys) -> None:
        self.capsys = capsys
        self.app_db = tmp_path / "appdata" / "app.db"
        self.principal = appdb.bootstrap_admin(self.app_db, "alice", "pw-alice")

    def login(self, store) -> None:
        for other in appdb.session_principals(self.app_db):
            appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, self.principal, store=store)

    def run(self, *argv: str):
        code = cli_module.main(list(argv))
        captured = self.capsys.readouterr()
        return code, captured.out, captured.err

    def repro(self, store, *argv: str):
        self.login(store)
        return self.run("mm-repro", *argv, "--store", str(store),
                        "--app-db", str(self.app_db))


@pytest.fixture()
def env(tmp_path, capsys):
    return Env(tmp_path, capsys)


QUERY_STATEMENT = 'FIND answer FOLLOWING "x" SIMILAR "数据库" TOP 10'


# ---------------------------------------------------------------- R1 相同 ⇒ 0


def test_r1_stamp_then_check_on_the_same_library_is_same(env, tmp_path):
    """同库自比 ⇒ 0，且抬头的五行**按顺序**都在、结论说得出"逐字节/逐字相同"。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")

    code, out, err = env.repro(library, "--stamp", str(artifact),
                               "--command", "mm-query", "--statement", QUERY_STATEMENT,
                               "--argv", "k=10", "--argv", "order=auto")
    assert code == 0, (out, err)
    lines = out.splitlines()
    for position, prefix in enumerate(HEADER_LINES):
        assert lines[position].startswith(prefix), (position, lines[position])
    # 第 3 行必须带那句不能省的话（tag 不是指纹）。
    assert "不证明内容" in lines[2]
    # 第 4 行的前缀与既有那一行逐字相同，后面追加维数与查询侧。
    assert re.match(r"^# 库记录: embedding=\S+ · \d+ 维 · 查询侧 ", lines[3]), lines[3]
    assert "state_tag" in lines[2]
    assert "state_digest" in out and CONTENT_DIGEST_ALGO in out
    manifest_path = Path(str(artifact) + ".manifest.json")
    assert manifest_path.is_file()
    assert str(manifest_path) in out

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 0, (out, err)
    assert out.splitlines()[0].startswith("状态：相同"), out
    assert "结论：相同" in out and "退出码 0" in out
    assert "逐字节" in out and "逐字" in out
    # 没有比的东西必须点名（store_id / 路径）。
    assert "store_id" in out


def test_r1_check_json_is_one_parseable_object(env, tmp_path):
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    code, out, err = env.repro(library, "--check", str(artifact), "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)
    assert payload["verdict"] == "same"
    assert payload["exit_code"] == 0
    assert payload["first_mismatch"] is None
    assert [key for key in payload["provenance"]] == ["store", "code", "method", "result"]


# ---------------------------------------------------------------- R2 第一处不同


def test_r2_one_byte_in_the_library_reports_the_state_level_first(env, tmp_path):
    """坏副本（改一个字节）⇒ 1，**第一处不同是状态**，不是结果。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0

    broken = tmp_path / "broken"
    broken.mkdir()
    import shutil
    shutil.copytree(library, broken, dirs_exist_ok=True)
    rows = broken / "answer.rows"
    data = bytearray(rows.read_bytes())
    # 找正文里的一个字节改掉：`-`→`=` 那类等价改动（长度、行数、JSON、UTF-8 全不变）。
    # 行段里存的是 JSON，所以找的是**转义后**的正文（`\n` 是两个字面字符）。
    needle = json.dumps(BODY_MULTILINE, ensure_ascii=False)[1:-1].encode("utf-8")
    prefix = json.dumps("第一行\n第二行 ", ensure_ascii=False)[1:-1].encode("utf-8")
    offset = data.index(needle) + len(prefix)
    assert data[offset] == ord("-")
    data[offset] = ord("=")
    rows.write_bytes(bytes(data))

    code, out, err = env.repro(broken, "--check", str(artifact))
    assert code == 1, (out, err)
    first = out.splitlines()[0]
    assert first.startswith("状态：不同"), out
    assert "state_digest" in first
    # 结果那一级的文字不许冒充"第一处不同"。
    assert "结果：未比" in out

    code, out, err = env.repro(broken, "--check", str(artifact), "--json")
    assert code == 1, (out, err)
    payload = json.loads(out)
    assert payload["first_mismatch"] == "state_digest", payload
    assert payload["state"]["verdict"] == "different"


def test_r2_the_state_level_still_wins_when_the_artifact_differs_too(env, tmp_path):
    """**库与产出物都变了** ⇒ 第一处不同仍然是状态（审查 M9：只动一边时这条恒真）。

    这条判据分两步，缺一步都不成立：

    ① 只动产出物（分数第 4 位小数）⇒ 第一处不同**必须是结果**——它证明这份夹具的
       "结果"真的不同，第二步才有意义；
    ② 库再改一个字节、产出物保持①那份 ⇒ 两边都不同，`first_mismatch` 必须是
       `state_digest`。顺序反了（先比结果）时，第②步会报 `result.digest` ⇒ 红。
    """
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0

    # ① 夹具自证：只改产出物 ⇒ 结果那一级不同。
    #    `_judge` 只有在前两级都**没有** mismatch 时才会比到结果 ⇒ 这一句同时证明
    #    状态与方法这一趟都是"相同"（否则第一处不同会落在它们身上）。
    _artifact(artifact, scores=("0.473910", "0.423000"))
    payload = json.loads(env.repro(library, "--check", str(artifact), "--json")[1])
    assert payload["first_mismatch"] == "result.digest", payload
    assert payload["result"]["verdict"] == "different", payload

    # ② 两边都动 ⇒ 状态优先（库不同时结果必然也不同，先报结果会把人引去"重算一遍"）。
    broken = _copy_with_one_byte_changed(library, tmp_path / "broken")
    code, out, err = env.repro(broken, "--check", str(artifact), "--json")
    assert code == 1, (out, err)
    payload = json.loads(out)
    assert payload["first_mismatch"] == "state_digest", payload
    assert payload["state"]["verdict"] == "different", payload
    assert payload["method"]["verdict"] == "skipped", payload
    assert payload["result"]["verdict"] == "skipped", payload

    code, out, err = env.repro(broken, "--check", str(artifact))
    assert code == 1, (out, err)
    assert out.splitlines()[0].startswith("状态：不同"), out
    assert "结果：未比" in out
    assert "第一处不同在 state_digest" in out


def test_r2_a_method_only_difference_is_reported_at_the_method_level(env, tmp_path):
    """库与产出物**一个字节都不动**，只动方法（查询文本走哪一侧）⇒ 第一处不同在方法层。

    这是 `test_r2_…artifact_differs_too` 的另一半：那边证明"状态压过结果"，这边证明
    "方法这一级自己会被报出来、而且不会被说成结果不同"。覆盖值走 `--check` 自己的
    `--embedding-side`（档案里记的是库声明的 `query`，这次显式覆盖成 `document`）。
    """
    library = _library(tmp_path / "lib")                    # 库声明 query
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0

    code, out, err = env.repro(library, "--check", str(artifact),
                               "--embedding-side", "document", "--json")
    assert code == 1, (out, err)
    payload = json.loads(out)
    assert payload["first_mismatch"] == "method.embedding.side", payload
    assert payload["method"]["mismatch"] == "method.embedding.side", payload
    assert payload["state"]["verdict"] == "same", payload
    assert payload["result"]["verdict"] == "skipped", payload

    code, out, err = env.repro(library, "--check", str(artifact),
                               "--embedding-side", "document")
    assert code == 1, (out, err)
    assert out.splitlines()[0].startswith("状态：相同"), out
    assert "方法：不同" in out and "embedding.side" in out
    assert "结果：未比" in out


def test_a_different_code_commit_is_a_method_level_difference(env, tmp_path, monkeypatch):
    """`code` 段真的参与判定：核对时的提交号与盖章时不同 ⇒ 1，且点名 `method.code.commit`。

    审查 M6 把这个循环改成 `for key in ()` 之后 24 条判据全绿——`code` 是"没有判据、
    却已经在真库上误判过一次"的那一段（§3.7：没有 `.git` 的归档把同一批字节判成"不同"）。
    这条判据钉的是**它参与比对**，不是它该判 1 还是 3（spec §4.5 的码表把"哪一格算缺读数"
    留给了下一轮，这里不自己发明：两边都有提交号而号不同 ⇒ "有可比项且不一致" ⇒ 1）。

    第三步顺带钉顺序：状态再变时，第一处不同必须回到状态，不是方法。
    """
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    # 夹具自证：同一份档案、同一个代码身份 ⇒ 0（"只有代码这一格变了"才有意义）。
    assert env.repro(library, "--check", str(artifact))[0] == 0

    archive_code = dict(_manifest_json(artifact)["code"])
    other_commit = "0123456789abcdef0123456789abcdef01234567"
    assert archive_code.get("commit") != other_commit, "夹具失效：假提交号恰好是真的那个"
    # **只改 current 的提交号**：档案仍是它自己那一份（自洽），变的是核对时的环境。
    monkeypatch.setattr(repro_module, "_code_identity",
                        lambda: {**archive_code, "commit": other_commit})

    code, out, err = env.repro(library, "--check", str(artifact), "--json")
    assert code == 1, (out, err)
    payload = json.loads(out)
    assert payload["first_mismatch"] == "method.code.commit", payload
    assert payload["method"]["mismatch"] == "method.code.commit", payload
    assert payload["result"]["verdict"] == "skipped", payload

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 1, (out, err)
    assert "方法：不同" in out and "code.commit" in out
    assert "结果：未比" in out

    # 状态与方法同时不同 ⇒ 状态优先（先证明输入是同一批字节，再谈方法）。
    broken = _copy_with_one_byte_changed(library, tmp_path / "broken")
    payload = json.loads(env.repro(broken, "--check", str(artifact), "--json")[1])
    assert payload["first_mismatch"] == "state_digest", payload
    assert payload["method"]["verdict"] == "skipped", payload


# ---------------------------------------------------------------- R3 缺一格 ⇒ 3


def test_r3_an_archive_with_only_the_state_tag_is_incomparable(env, tmp_path):
    """档案只有 `state_tag`（同一份库）⇒ **3**，文案点名缺的那一格；不许判 0。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    payload = _manifest_json(artifact)
    # 手写一份"只到提交点形状"的档案：tag 是真的、digest 拿掉。
    payload["store"].pop("state_digest")
    payload["store"].pop("state_digest_algo")
    _write_manifest(artifact, payload)

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 3, (out, err)
    assert out.splitlines()[0].startswith("状态：不可比"), out
    assert "state_digest" in out and "只够判" in out
    assert "结论：不可比" in out
    assert "退出码 3" in out

    code, out, err = env.repro(library, "--check", str(artifact), "--json")
    assert code == 3, (out, err)
    payload = json.loads(out)
    assert payload["verdict"] == "incomparable"
    assert any(item["cell"] == "store.state_digest" for item in payload["missing"])


# ---------------------------------------------------------------- R4 换目录 ⇒ 0


def test_r4_the_same_bytes_at_another_path_are_still_same(env, tmp_path):
    """搬一份库到另一个路径：`store_id` 变了、**判定不变**（C7）。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    moved = tmp_path / "moved"
    moved.mkdir()
    import shutil
    shutil.copytree(library, moved, dirs_exist_ok=True)
    assert appdb.store_id(library) != appdb.store_id(moved)     # 夹具真的换了身份

    code, out, err = env.repro(moved, "--check", str(artifact))
    assert code == 0, (out, err)
    assert "store_id" in out                                    # 只进说明段


# ---------------------------------------------------------------- R5 打印精度


def test_r5_result_digest_is_computed_at_the_printed_precision(env, tmp_path):
    """第 5 位小数不参与（6 位原件按 4 位算）；第 4 位参与。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    manifest = _manifest_json(artifact)
    assert manifest["result"]["score_digits"] == 4
    assert manifest["result"]["n_rows"] == 2
    assert manifest["result"]["columns"] == ["score", "src_id", "body_text"]

    # ① 改**第 5 位**（0.472810 → 0.472840）：4 位精度下是同一个数 ⇒ 0。
    _artifact(artifact, scores=("0.472840", "0.423000"))
    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 0, (out, err)

    # ② 改**第 4 位**（0.472810 → 0.473910）：4 位精度下不同 ⇒ 1，且是结果那一级。
    _artifact(artifact, scores=("0.473910", "0.423000"))
    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 1, (out, err)
    payload = json.loads(env.repro(library, "--check", str(artifact), "--json")[1])
    assert payload["first_mismatch"] == "result.digest", payload


# ---------------------------------------------------------------- R6 格式不认识 ⇒ 5


def test_r6_an_unknown_study_schema_is_unsupported(env, tmp_path):
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    payload = _manifest_json(artifact)
    payload["schema"] = "sentidb.study/2"                     # 正文仍是合法的 1 号体
    _write_manifest(artifact, payload)

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 5, (out, err)
    assert "sentidb.study/2" in err and "sentidb.study/1" in err


def test_r6_a_manifest_that_is_not_json_is_unsupported(env, tmp_path):
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    Path(str(artifact) + ".manifest.json").write_text("不是 JSON", encoding="utf-8")
    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 5, (out, err)


def test_inner_sections_of_the_wrong_shape_are_unsupported_not_a_traceback(env, tmp_path):
    """段内形状不对（`method.argv` 是字符串）⇒ **5**；不许抛 Traceback。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    payload = _manifest_json(artifact)
    payload["method"]["argv"] = "k=10"                      # 本该是对象
    _write_manifest(artifact, payload)
    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 5, (out, err)
    assert "argv" in err


def test_stamp_json_keeps_stdout_parseable_and_warns_on_stderr(env, tmp_path):
    """`--json` 的 stdout 只能有 JSON：判不出的那一句走 stderr。"""
    library = _library(tmp_path / "old", embedding=None)
    artifact = _artifact(tmp_path / "out.csv")
    code, out, err = env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                               "--statement", QUERY_STATEMENT, "--json")
    assert code == 0, (out, err)
    payload = json.loads(out)                               # 整份可解析
    assert payload["schema"] == "sentidb.study/1"
    assert "不足以判" in err


# ---------------------------------------------------------------- R7 只读


def test_r7_check_writes_nothing_to_the_library_not_even_an_orphan_tail(env, tmp_path):
    """`--check` 开的是 `recover="report"`：孤儿尾巴不许被截、`LOCK` 不许被写。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    # 故意留一段孤儿尾巴（崩在一笔提交中间的合法状态）。挑 `versions.log`：它在
    # `lengths` 覆盖面里，但本命令的读数一个都不解析它（`state_digest` 只读前缀）。
    with open(library / "versions.log", "ab") as handle:
        handle.write(b"ORPHAN-TAIL-4KB" * 256)
    before = _file_states(library)

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 0, (out, err)                              # 尾巴不进摘要（C3）
    assert _file_states(library) == before, "check 写了库：孤儿尾巴被截 / LOCK 被建"


# ---------------------------------------------------------------- R8 不许覆盖


def test_r8_stamp_refuses_to_overwrite_and_leaves_zero_bytes_touched(env, tmp_path):
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    manifest_path = Path(str(artifact) + ".manifest.json")
    manifest_path.write_bytes(b"SENTINEL-NOT-A-MANIFEST")
    before = (manifest_path.stat().st_size, manifest_path.stat().st_mtime_ns,
              manifest_path.read_bytes())

    code, out, err = env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                               "--statement", QUERY_STATEMENT)
    assert code == 3, (out, err)
    assert (manifest_path.stat().st_size, manifest_path.stat().st_mtime_ns,
            manifest_path.read_bytes()) == before
    assert "已存在" in err


# ---------------------------------------------------------------- R9 两个模式


def test_r9_exactly_one_mode_is_required(env, tmp_path):
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    code, out, err = env.repro(library, "--stamp", str(artifact), "--check", str(artifact))
    assert code == 3, (out, err)
    code, out, err = env.repro(library)
    assert code == 3, (out, err)


# ---------------------------------------------------------------- R10 老库 ⇒ 3


def test_r10_an_old_library_cannot_prove_the_side_so_it_is_incomparable(env, tmp_path):
    """类名记了、模型与查询侧没记（老库）：查询文本的方法 ⇒ **3**，不是 0。"""
    library = _library(tmp_path / "old", embedding=None)
    artifact = _artifact(tmp_path / "out.csv")
    code, out, err = env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                               "--statement", QUERY_STATEMENT)
    assert code == 0, (out, err)                              # 档案写得出来
    # 但这份档案不足以判"相同"：抬头必须当场说出来。
    assert "不足以判" in out
    assert "model" in out or "模型" in out

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 3, (out, err)
    assert "结论：不可比" in out
    payload = json.loads(env.repro(library, "--check", str(artifact), "--json")[1])
    cells = {item["cell"] for item in payload["missing"]}
    assert "method.embedding.model" in cells
    assert "method.embedding.side" in cells

    # 反过来：**不编码文本**的方法不受模型身份影响 ⇒ 同一份档案能判"相同"。
    plain = _artifact(tmp_path / "plain.csv")
    assert env.repro(library, "--stamp", str(plain), "--command", "mm-relational",
                     "--statement", "FIND answer TOP 10")[0] == 0
    code, out, err = env.repro(library, "--check", str(plain))
    assert code == 0, (out, err)


# ---------------------------------------------------------------- R11 覆盖


def test_r11_the_side_override_is_visible_and_changes_the_method_digest(env, tmp_path):
    """库声明 `document`；`--embedding-side query` 覆盖 ⇒ 抬头必须印出覆盖值与声明。"""
    library = _library(tmp_path / "lib", embedding=DocSideEmbedding())
    one = _artifact(tmp_path / "one.csv")
    two = _artifact(tmp_path / "two.csv")

    assert env.repro(library, "--stamp", str(one), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    code, out, err = env.repro(library, "--stamp", str(two), "--command", "mm-query",
                               "--statement", QUERY_STATEMENT,
                               "--embedding-side", "query")
    assert code == 0, (out, err)
    header = out.splitlines()[3]
    assert "查询侧 query" in header and "本次显式覆盖" in header and "document" in header

    first = _manifest_json(one)["method"]
    second = _manifest_json(two)["method"]
    assert first["embedding"]["side"] == "document"
    assert second["embedding"]["side"] == "query"
    assert second["embedding"]["side_source"] == "explicit"
    # 覆盖真的进了方法指纹（不是只影响文案）。
    assert first["method_digest"] != second["method_digest"]


# ---------------------------------------------------------------- R12 编码侧进指纹


def test_r12_the_query_side_is_part_of_the_method_fingerprint(env, tmp_path):
    """`--similar` / 查询文本 ⇒ 方法与指纹里必须能读出"用了哪一侧"。"""
    library = _library(tmp_path / "lib")                       # 声明 query
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-vector",
                     "--argv", "similar=数据库", "--argv", "k=10")[0] == 0
    method = _manifest_json(artifact)["method"]
    assert method["embedding"]["query_text"] is True
    assert method["embedding"]["side"] == "query"
    assert method["embedding"]["side_source"] == "library"
    assert method["embedding"]["recorded"] == "StubEmbedding"

    # 没有查询文本的方法：这一格是"没用到"，不是"未记录"。
    plain = _artifact(tmp_path / "plain.csv")
    assert env.repro(library, "--stamp", str(plain), "--command", "mm-relational",
                     "--statement", "FIND answer TOP 10")[0] == 0
    assert _manifest_json(plain)["method"]["embedding"]["side"] == "none"
    assert _manifest_json(plain)["method"]["embedding"]["query_text"] is False


# ---------------------------------------------------------------- R13 不写审计


def test_r13_neither_mode_writes_the_audit_table(env, tmp_path):
    """档案住产物旁边，不进 `app.db`（D-59 ⑧ 不反转）。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    before = _audit_rows(env.app_db)
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    assert env.repro(library, "--check", str(artifact))[0] == 0
    assert _audit_rows(env.app_db) == before == 0


# ---------------------------------------------------------------- R14 档案自洽


def test_r14_a_hand_edited_method_is_caught_by_its_own_digest(env, tmp_path):
    """改档案里的 `statement` 一个字节 ⇒ 1（`method_digest` 对不上），不是 0。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    payload = _manifest_json(artifact)
    payload["method"]["statement"] = payload["method"]["statement"].replace("数据库", "資料庫")
    _write_manifest(artifact, payload)

    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 1, (out, err)
    parsed = json.loads(env.repro(library, "--check", str(artifact), "--json")[1])
    assert parsed["first_mismatch"] == "method_digest", parsed


# ---------------------------------------------------------------- 档案形状


def test_the_manifest_has_the_documented_shape(env, tmp_path):
    """四段齐全、读数与引擎同源（不是另算一份）。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT,
                     "--argv", "k=10", "--argv", "order=auto")[0] == 0
    manifest = _manifest_json(artifact)
    assert [key for key in manifest] == ["schema", "created_at", "store", "code",
                                         "method", "result"]
    assert manifest["schema"] == "sentidb.study/1"
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$",
                    manifest["created_at"]), manifest["created_at"]

    readout = None
    store = MultiModelStore(str(library), recover="report")
    try:
        readout = content_readout(store)
        expected_tag = state_tag(store)
        assert manifest["store"]["state_tag"] == expected_tag
        assert manifest["store"]["state_tag_algo"] == STATE_TAG_ALGO
        assert manifest["store"]["state_digest"] == readout["state_digest"]
        assert manifest["store"]["state_digest_algo"] == CONTENT_DIGEST_ALGO
        assert manifest["store"]["bytes_hashed"] == readout["bytes_hashed"]
        assert manifest["store"]["head"] == int(store.head)
        assert manifest["store"]["next_seq"] == int(store.next_seq)
        assert manifest["store"]["kinds"] == {kind: int(store.live_rows(kind))
                                              for kind in store.kinds()}
        assert manifest["store"]["embedding"]["name"] == "StubEmbedding"
        assert manifest["store"]["embedding"]["model"] == "stub/model-v1"
        assert manifest["store"]["embedding"]["query_side"] == "query"
    finally:
        store.close()
    # `store_id` 只用来"说明是哪一份副本"，并写清它不参与判定。
    assert manifest["store"]["store_id"] == appdb.store_id(library)
    assert "不参与判定" in manifest["store"]["store_id_basis"]

    assert manifest["method"]["command"] == "mm-query"
    assert manifest["method"]["statement"] == QUERY_STATEMENT
    assert manifest["method"]["argv"] == {"k": 10, "order": "auto"}
    assert manifest["method"]["print"] == {"score_digits": 4}
    assert manifest["method"]["method_digest_algo"] == "sha256/method/1"
    assert re.fullmatch(r"[0-9a-f]{16}", manifest["method"]["method_digest"])
    assert re.fullmatch(r"[0-9a-f]{16}", manifest["result"]["digest"])
    assert manifest["result"]["digest_algo"] == "sha256/rows/1"
    assert manifest["result"]["sample"][0][2] == BODY_MULTILINE


def test_the_result_digest_covers_the_body_not_only_the_scores(env, tmp_path):
    """改正文（不动分数）⇒ 结果不同：digest 覆盖整行，不是只覆盖 score 列。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    original = _manifest_json(artifact)["result"]["digest"]
    _artifact(artifact, scores=("0.472810", "0.423000"))
    text = artifact.read_text(encoding="utf-8").replace("两个短横", "两个—短横")
    artifact.write_text(text, encoding="utf-8")
    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 1, (out, err)
    assert _manifest_json(artifact)["result"]["digest"] == original


# ---------------------------------------------------------------- 边界


def test_a_missing_artifact_or_manifest_is_a_data_error(env, tmp_path):
    library = _library(tmp_path / "lib")
    code, out, err = env.repro(library, "--stamp", str(tmp_path / "nope.csv"),
                               "--command", "mm-query")
    assert code == 1, (out, err)
    artifact = _artifact(tmp_path / "out.csv")
    code, out, err = env.repro(library, "--check", str(artifact))
    assert code == 1, (out, err)
    assert "档案不存在" in err


def test_stamp_requires_a_command_and_a_produced_artifact(env, tmp_path):
    """`--command` 不给 ⇒ 3（写一份判不出「相同」的档案等于写一个以后补不上的默认值）。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    code, out, err = env.repro(library, "--stamp", str(artifact))
    assert code == 3, (out, err)
    assert "--command" in err
    # 传了**档案名**当产出物 ⇒ 3（档案由产出物派生，不接受反向输入）。
    code, out, err = env.repro(library, "--stamp", str(artifact) + ".manifest.json",
                               "--command", "mm-query")
    assert code == 3, (out, err)


def test_a_different_score_precision_makes_the_result_incomparable(env, tmp_path):
    """打印精度是口径：档案记 4 位、这次按 6 位 ⇒ **3**，不是「不同」也不是「相同」。"""
    library = _library(tmp_path / "lib")
    artifact = _artifact(tmp_path / "out.csv")
    assert env.repro(library, "--stamp", str(artifact), "--command", "mm-query",
                     "--statement", QUERY_STATEMENT)[0] == 0
    code, out, err = env.repro(library, "--check", str(artifact), "--score-digits", "6")
    assert code == 3, (out, err)
    payload = json.loads(env.repro(library, "--check", str(artifact),
                                   "--score-digits", "6", "--json")[1])
    cells = {item["cell"] for item in payload["missing"]}
    assert "result.score_digits" in cells
    assert "method.print.score_digits" in cells


def test_help_lists_both_modes_and_the_three_exit_codes(env, tmp_path):
    code, out, err = env.run("mm-repro", "--help")
    assert code == 0, (out, err)
    assert "--stamp" in out and "--check" in out
    assert "0" in out and "1" in out and "3" in out
    assert "不可比" in out
