"""`in` 集合查询（M3 回归）+ `--order -col` 的写法。

## 为什么单独一个文件

`in` 曾经**全线崩**：`_check_literal_family` 在 M3 加 `Contains` 时漏了 `InSet`
（它没有 `.value`，值域是 `.values`），于是任何集合查询都在编译期抛 AttributeError。
集合是谓词语言的核心节点，所以这组用例钉的是"**所有入口**都能用 `in`"：

* `mm-relational --where`；
* `mm-agg --where`（另一条命令、同一份谓词）；
* `--from` 制品上（行源换了，谓词还得一样）；
* **空集 `in []` ⇒ 0 行，不是全表**（`predicate.InSet` 的语义：谁也不匹配）。
"""
from __future__ import annotations

import json

import pytest

from sentidb import appdb
from sentidb import result as result_module
from sentidb.cli import _glue_negative_values, main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 8


def _make_store(path):
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for index, voteup in enumerate((0, 1, 2, 3)):
        text = f"正文 {index}"
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": voteup, "comment_count": 0,
                       "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


class Env:
    def __init__(self, root, app_db, store, alice, cli) -> None:
        self.root = root
        self.app_db = app_db
        self.store = store
        self.alice = alice
        self.cli = cli

    def run(self, command: str, *extra: str):
        return self.cli(command, *extra, "--store", str(self.store),
                        "--app-db", str(self.app_db))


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


def _rows(out: str) -> list:
    document = json.loads(out)
    rows = document["rows"]
    return rows if isinstance(rows, list) else [rows]


# ---------------------------------------------------------------- `in` 能跑


def test_in_on_a_numeric_column(env):
    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--where", "src_id in [1000, 1001]", "--json")
    assert code == 0, (out, err)
    assert len(_rows(out)) == 2, out


def test_in_on_another_column(env):
    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--where", "voteup_count in [0, 1]", "--json")
    assert code == 0, (out, err)
    assert len(_rows(out)) == 2, out


def test_an_empty_set_matches_nothing_not_everything(env):
    """**空集 ≠ 全表**：`in []` 的语义是"谁也不匹配"（0 行）。"""
    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--where", "src_id in []", "--json")
    assert code == 0, (out, err)
    assert _rows(out) == [], out
    document = json.loads(out)
    assert document["readings"]["matched"] == 0, document["readings"]


def test_in_also_works_under_mm_agg(env):
    code, out, err = env.run("mm-agg", "--kind", "answer",
                             "--where", "voteup_count in [0, 1]", "--json")
    assert code == 0, (out, err)
    document = json.loads(out)
    assert document["denominator"]["rows"] == 2, document["denominator"]


def test_in_works_on_a_result_artifact(env):
    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--limit", "4", "--into", "four")
    assert code == 0, (out, err)
    # ⚠️ 制品里的行是**不带类型的 JSON**（src_id 存的是字符串），所以 --from 这一路
    # 要用带引号的字面量；in 本身在两条路上都通（这条用例钉的是"命令能跑 + 命中 2 条"）。
    code, out, err = env.run("mm-relational", "--kind", "answer", "--from", "four",
                             "--where", "src_id in ['1000', '1002']", "--json")
    assert code == 0, (out, err)
    assert len(_rows(out)) == 2, out


# ---------------------------------------------------------------- `--order -col`


def test_a_negative_order_value_is_glued_for_the_parser():
    """`--order -col`：argparse 会把 `-col` 当选项 ⇒ 解析前粘成 `--order=-col`。"""
    assert _glue_negative_values(["--order", "-voteup_count", "--kind", "answer"]) == \
        ["--order=-voteup_count", "--kind", "answer"]
    # 不误伤：别的选项后面的负数/普通值原样
    assert _glue_negative_values(["--limit", "5", "--store", "x"]) == \
        ["--limit", "5", "--store", "x"]


def test_descending_order_works_in_both_writings(env):
    for extra in (("--order", "-voteup_count"), ("--order=-voteup_count",)):
        code, out, err = env.run("mm-relational", "--kind", "answer", *extra,
                                 "--json")
        assert code == 0, (extra, out, err)
        document = json.loads(out)
        assert document["query"]["order"], document["query"]
        first = _rows(out)[0]
        # `--json` 的 rows 是位置数组；第一行应当是赞数最大的那条（1003，赞 3）
        assert first[0] == "1003", (extra, first)

# ---------------------------------------------------------------- 类型后备（弱类型制品）


def test_an_artifact_matches_numbers_and_strings_alike(env):
    """制品的行是不带类型的 JSON：`in [1000, 1002]` 与 `in ['1000', '1002']` **同结果**。

    修之前数字写法**静默 0 行**（rc=0）——比"列不存在退 3"危险：用户会以为没有数据。
    """
    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--limit", "4", "--into", "four")
    assert code == 0, (out, err)

    results = {}
    for clause in ("src_id in [1000, 1002]", "src_id in ['1000', '1002']"):
        code, out, err = env.run("mm-relational", "--kind", "answer", "--from", "four",
                                 "--where", clause, "--json")
        assert code == 0, (clause, out, err)
        results[clause] = _rows(out)
    assert len(results["src_id in [1000, 1002]"]) == 2, results
    assert results["src_id in [1000, 1002]"] == results["src_id in ['1000', '1002']"], results

    for clause in ("src_id == 1000", "src_id == '1000'"):
        code, out, err = env.run("mm-relational", "--kind", "answer", "--from", "four",
                                 "--where", clause, "--json")
        assert code == 0, (clause, out, err)
        assert len(_rows(out)) == 1, (clause, out)


def test_the_fallback_does_not_mix_1_with_1_point_0():
    """后备只比**字符串**：`"1.0"` 与 `"1"` 不互相命中（防误配的直接判据）。"""
    from sentidb import predicate

    assert predicate._loose_eq(1000, "1000") is True
    assert predicate._loose_eq("1000", 1000) is True
    assert predicate._loose_eq("1.0", "1") is False
    assert predicate._loose_eq("1.0", 1) is False
    assert predicate._loose_eq("1", "1.0") is False
    # 数值相等走**真值那一支**（1 与 1.0 在数值上是同一个数，不是后备造成的）
    assert predicate._loose_eq(1, 1.0) is True
    # `None` / 布尔不参与后备（`str(None) == "None"` 会造假命中）
    assert predicate._loose_eq(None, "None") is False
    assert predicate._loose_eq(True, 1) is False


def test_a_typed_row_still_compares_by_value():
    """库上那条路：执行器的相等判断对**有类型的行**结果不变（`= 1` 与 `= "1"` 都命中）。"""
    from sentidb.predicate import Compare
    from sentidb.relational.executor import _matches

    row = {"voteup_count": 1}
    assert _matches(row, Compare("answer.voteup_count", "==", 1)) is True
    assert _matches(row, Compare("answer.voteup_count", "==", "1")) is True
    # `1.0` 与 `1` 在数值上相等 ⇒ 命中；但字符串 "1.0" 与 "1" 不混（见上一条）
    assert _matches(row, Compare("answer.voteup_count", "==", 1.0)) is True
    assert _matches(row, Compare("answer.voteup_count", "!=", "1.0")) is True


def test_the_library_path_keeps_its_strict_gate(env):
    """**库上筛行为不变**：数字列配引号字面量仍然退 3（编译期那条闸没拆）。"""
    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--where", "src_id == '1000'", "--json")
    assert code == 3, (out, err)
    assert "数字列" in err, err

    code, out, err = env.run("mm-relational", "--kind", "answer",
                             "--where", "src_id == 1000", "--json")
    assert code == 0, (out, err)
    assert len(_rows(out)) == 1, out
