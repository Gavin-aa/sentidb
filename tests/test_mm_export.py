"""`mm-export` 的判据（研究面 03：导出与交付）—— 每一条都先见过它红。

## 五条硬线（都在这个文件里钉，且都能说出"改坏哪一行会红"）

1. **多行正文在 CSV 里第 2 行仍在同一个单元格**（X2 / E1）：夹具里一条正文 3 行、
   一条 **182 行**。红的样子：writer 用 `\\n` 当终止符却不引用，或把正文里的 `\\n`
   换成空格 ⇒ `csv.reader` 读回的记录数变多 / 第 2 行不在格子里。
2. **提交一条新行之后 `--at 旧head` 的导出逐字节相同**（Y1 / E4）。红的样子：实现
   忽略 `--at` 走 `all_rows`（永远读当前）⇒ 第二次导出的 sha256 变了。
3. **三种空各有一个计数**（X1 / E6）：全 `null` 一列、有缺键一列、有空串一列。
   红的样子：writer 把 `None` 与 `""` 都写成 `""`，或 codebook 用 `row.get()` 统一计数
   ⇒ `n_null` / `n_absent` / `n_blank` 被压成一个数。
4. **`manifest.json` 的 `as_of` 是数字**（不是 `"head"`、不是字符串）。红的样子：写
   `"head"` 的 manifest 明天仍然"对"，而数据已经变了。
5. **每个文件的 sha256 与盘上一致**（manifest 里的 `files[]`）。红的样子：先写盘后
   算摘要、或把 `generated_at` 写进数据文件 ⇒ 对不上。

## 夹具（`D-84`：输入要覆盖真库的难点，不能只造"一行一句、无引号、无空值"）

一条正文含 `\\n` / `,` / `"` / `--` / `<a href=…>`；一条 **182 行**；一条空串；
`excerpt` 整列 `null`；`updated_at` 缺键；一条墓碑；`comment` 零行；`user` 是 32 位
hex、其余是十进制数字（两套主键空间）；同名数字 `999` 同时在 `answer` 与 `pin` 里
（裸编号必须拒绝猜）。

## 先看红的记录

每条判据都不是"写完就跑绿"：实施时逐条把实现改坏一次、确认红、再还原。红的样子
写在每个用例的 docstring 里（`# 红：…` 那一行）。

## 2026-11-09：review 03 点名的三条**恒真**判据（改坏实现照样绿）已修

* **M4**（`test_codebook_six_note_rules_are_exact`）：夹具里只有"全 null"的列，所以把
  `n_null == n_rows` 改成 `> 0` 输出一个字节都不变。现在多一列 `follower_count`（1 个
  null、3 行都有这个键，照真库 `user.follower_count` 的 39/1139 的形状）：断言它**没有**
  「整列都是 null」那句话，且全 null 那一列**必须**有——两个方向都钉。
* **M8**（`test_the_workspace_filter_is_a_number_on_the_kind_and_ids_paths`）：区过滤以前
  只在 `--from-query` 那条路断过（走 `cli._filter_to_workspace`），而 `--kind` /
  `--from-ids` 走的是 `exports._filter_rows`——丢了几条记 0 也全绿。现在造一个真区
  （84 条活行、1 个成员，真库读数就是 `84 → 83 → 1`），两条路都断
  `区过滤 == 83 / 导出 == 1`，并加一条"没给 `--workspace` ⇒ 区过滤 0 / 导出 84"的对照。
* **M10**（`test_n_distinct_counts_real_values_per_column` +
  `test_three_kinds_of_empty_get_three_counts`）：`n_distinct` 以前只断过 `== 0` 的两处，
  恒写 0 也全绿。现在断**精确值**（`user.gender` ⇒ 3、`answer.is_collapsed` ⇒ 2、
  `body_text` ⇒ 4、`updated_at` ⇒ 1；行数超过 `N_DISTINCT_LIMIT` ⇒ `—`）。
"""

from __future__ import annotations

import ast
import base64
import csv
import io
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.mmcmd import exports
from sentidb.multimodel import MultiModelStore, PutOp
from sentidb.querylang import parse_query
from sentidb.relational import loader

DIM = 8
ALPHA = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
BETA = [0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
REPO = Path(__file__).resolve().parents[1]
MULTILINE = '第一行\n第二行, 有逗号\n第三行 -- 与 "引号" 和 <a href="x">链接</a>'
LONG_BODY = "\n".join(
    f"第 {line} 行：这是多行正文，第 {line} 行，含逗号, 含引号\" 含 -- 和 <a href=\"x\">a</a>"
    for line in range(1, 183))


# ---------------------------------------------------------------- 夹具

def _build(tmp_path: Path) -> tuple[Path, Path, int]:
    """造一个小库（六类里的五类有行、comment 零行）+ 一个已登录的旁路库。"""
    store_path = tmp_path / "mm"
    store = loader.create_multimodel_store(store_path, embedding=HashingEmbedding(dim=DIM))
    store.put(EntityKey("answer", 999), row={
        "src_id": 999, "author_id": "b" * 32, "question_id": 7,
        "body_text": MULTILINE, "body_html": "<p>第一行</p>",
        "excerpt": None, "created_at": 1690000000, "updated_at": 1690000100,
        "voteup_count": 5, "like_count": 1, "comment_count": 2,
    }, vector=ALPHA)
    store.put(EntityKey("answer", 1001), row={
        "src_id": 1001, "author_id": "b" * 32, "question_id": 7,
        "body_text": "", "excerpt": None, "created_at": 1690000200,
        "voteup_count": 0,
    }, vector=BETA)
    store.put(EntityKey("answer", 1002), row={
        "src_id": 1002, "author_id": "u2", "question_id": 7,
        "body_text": "普通正文", "excerpt": None, "created_at": 1690000300,
        "voteup_count": 9, "is_collapsed": 0,
    }, vector=ALPHA)
    store.put(EntityKey("answer", 1003), row={
        "src_id": 1003, "author_id": "b" * 32, "question_id": 7,
        "body_text": LONG_BODY, "excerpt": None, "created_at": 1690000400,
        "voteup_count": 3,
    }, vector=BETA)
    # 墓碑：写进去、再删掉（`--kind` 的漏斗要能数出它；`--from-ids` 要把它当缺失）
    store.put(EntityKey("answer", 2000), row={
        "src_id": 2000, "body_text": "已经被删掉的一条", "created_at": 1690000500,
    }, vector=BETA)
    store.delete_many([EntityKey("answer", 2000)])
    # 另一个 kind（多 kind 顺序 + 同名数字 999 的两套身份空间）
    store.put(EntityKey("question", 7), row={
        "src_id": 7, "title": "问题标题", "created_at": 1690000000,
    }, vector=ALPHA)
    store.put(EntityKey("pin", 999), row={
        "src_id": 999, "author_id": "b" * 32, "body_text": "同号的 pin",
        "created_at": 1690000000, "like_count": 1,
    }, vector=BETA)
    # 用户：32 位 hex 主键（与十进制数字是两套空间）+ 一条关注边（供 FOLLOWING）
    store.put_row(EntityKey("user", "a" * 32), {
        "src_id": "a" * 32, "url_token": "alice", "name": "Alice"})
    store.put_row(EntityKey("user", "b" * 32), {
        "src_id": "b" * 32, "url_token": "bob", "name": "Bob"})
    store.put_edge("follow", "a" * 32, "b" * 32)
    store.close()

    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)
    return store_path, app_db, admin


class World:
    """一个夹具世界：库、旁路库、跑命令的唯一入口（每次 `out` 一个目录）。"""

    def __init__(self, tmp_path: Path, store: Path, app_db: Path, admin: int, capsys):
        self.tmp = tmp_path
        self.store = store
        self.app_db = app_db
        self.admin = admin
        self._capsys = capsys

    def run(self, *extra: str, out: str = "out") -> tuple[int, str, str]:
        code = main(["mm-export", "--store", str(self.store), "--app-db", str(self.app_db),
                     "--out", str(self.tmp / out), *extra])
        captured = self._capsys.readouterr()
        return code, captured.out, captured.err

    def out(self, name: str = "out") -> Path:
        return self.tmp / name

    def bundle(self, name: str = "out") -> dict[str, Path]:
        return {path.name: path for path in self.out(name).iterdir()}

    def manifest(self, name: str = "out") -> dict:
        path = next(self.out(name).glob("*.manifest.json"))
        return json.loads(path.read_text("utf-8"))


@pytest.fixture
def world(tmp_path, capsys, monkeypatch) -> World:
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    store, app_db, admin = _build(tmp_path)
    return World(tmp_path, store, app_db, admin, capsys)


def _records(path: Path) -> list[dict]:
    text = path.read_text("utf-8")
    return [json.loads(line) for line in text.splitlines()]


def _csv_rows(path: Path) -> list[list[str]]:
    text = path.read_text("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def _data_file(out: Path) -> Path:
    candidates = [path for path in out.iterdir()
                  if path.suffix in (".jsonl", ".csv") and ".codebook." not in path.name]
    assert len(candidates) == 1, [path.name for path in out.iterdir()]
    return candidates[0]


def _stage(funnel: list[dict], name: str) -> int:
    for stage in funnel:
        if stage["stage"] == name:
            return stage["n"]
    raise AssertionError(f"漏斗里没有「{name}」那一层：{funnel}")


# ================================================================ X2 / E1：多行正文

def test_csv_keeps_a_multiline_body_in_one_cell(world: World) -> None:
    """**X2 / E1（硬线）**：多行正文在 CSV 里仍是**一个**单元格，第 2 行原样在里面。

    # 红：writer 用 `\n` 当终止符却不引用 ⇒ 182 行正文被撕成 182 条记录；
    # 红：把正文里的 `\n` 换成空格 ⇒ 第 2 行的内容不在格子里。
    """
    code, _out, err = world.run("--kind", "answer", "--format", "csv")
    assert code == 0, (code, err)
    data = _data_file(world.out())
    records = _csv_rows(data)
    header, rows = records[0], records[1:]
    assert len(rows) == 4, f"4 条活行 = 4 条记录，实际 {len(rows)}（多行正文被撕开了）"
    assert {len(row) for row in rows} == {len(header)}

    body = header.index("body_text")
    by_id = {row[header.index("src_id")]: row for row in rows}
    cell = by_id["999"][body]
    assert "\n" in cell, repr(cell)
    assert cell.split("\n")[1] == "第二行, 有逗号", cell.split("\n")
    assert '"引号"' in cell and "--" in cell and '<a href="x">' in cell

    long_cell = by_id["1003"][body]
    assert long_cell.count("\n") == 181, long_cell.count("\n")
    assert long_cell.split("\n")[1].startswith("第 2 行："), long_cell.split("\n")[1]

    # 方言：BOM + CRLF 终止符；格子里的裸 `\n` 只可能来自被引号包住的正文
    raw = data.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.count(b"\r\n") == len(records), raw.count(b"\r\n")


def test_csv_dialect_is_rfc4180_minimal_and_comes_from_one_writer() -> None:
    """**X3 / E2**：方言唯一——`\\r\\n` + 最小引用 + 可选 BOM；writer 只有一处。

    # 红：有人另写一个 writer（`csv.writer` 出现 2 次）或写死 `QUOTE_ALL`
    #     ⇒ 不含逗号的格子也被引号包起来（下面的断言红）。
    """
    plain = exports.render_csv(["a", "b"], [["x", "y"]], bom=False)
    assert plain == b'a,b\r\nx,y\r\n', plain          # 最小引用：不需要引号就不加
    quoted = exports.render_csv(["a"], [['x,y "z"\nw']], bom=False)
    assert quoted == b'a\r\n"x,y ""z""\nw"\r\n', quoted
    assert exports.render_csv(["a"], [["x"]]).startswith(b"\xef\xbb\xbf")
    assert not exports.render_csv(["a"], [["x"]], bom=False).startswith(b"\xef\xbb\xbf")

    tree = ast.parse(Path(exports.__file__).read_text("utf-8"))
    writer_calls = [node for node in ast.walk(tree)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "writer"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "csv"]
    dumps_calls = [node for node in ast.walk(tree)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr == "dumps"
                   and isinstance(node.func.value, ast.Name)
                   and node.func.value.id == "json"]
    assert len(writer_calls) == 1, "CSV writer 必须只有一处（render_csv）"
    assert len(dumps_calls) == 1, "json.dumps 必须只有一处（_json_text）"


# ================================================================ X1 / E6：三种空

def test_three_kinds_of_empty_get_three_counts(world: World) -> None:
    """**X1 / E6（硬线）**：`null`、缺键、空串在 JSONL 与 codebook 里各分得开。

    # 红：writer 把 `None` 与 `""` 都写 `""` ⇒ JSONL 里 `body_text` 不再是 `""`；
    # 红：codebook 用 `row.get(column)` 统一计数 ⇒ `n_absent` 永远 0，
    #     而三态被压成一个数（"缺失率"这个词会让读者不去怀疑）；
    # 红：`n_distinct` 恒写 0 ⇒ 下面那四个精确读数（4 / 4 / 1 / 0）红（review M10）。
    """
    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    records = _records(_data_file(world.out()))
    by_id = {record["src_id"]: record for record in records}

    # ① 键在、值是 null：`excerpt` 每一行都在、都是 None
    assert all("excerpt" in record and record["excerpt"] is None for record in records)
    # ② 行里没有这个键：`updated_at` 只有 999 那一行有，其余三行**键不存在**（不是 null）
    assert by_id[999]["updated_at"] == 1690000100
    assert "updated_at" not in by_id[1001]
    assert "updated_at_sh" not in by_id[1001]
    # ③ 键在、值是空串：1001 的正文是 ""
    assert by_id[1001]["body_text"] == ""

    codebook = _csv_rows(next(world.out().glob("*.codebook.csv")))
    header = codebook[0]
    rows = {row[header.index("column")]: dict(zip(header, row)) for row in codebook[1:]}
    assert rows["excerpt"]["n_null"] == "4" and rows["excerpt"]["n_absent"] == "0"
    assert rows["excerpt"]["json_type"] == "all_null"
    assert rows["updated_at"]["n_absent"] == "3" and rows["updated_at"]["n_null"] == "0"
    assert rows["updated_at"]["n_present"] == "1"
    assert rows["body_text"]["n_blank"] == "1" and rows["body_text"]["n_present"] == "4"
    assert rows["body_text"]["n_null"] == "0" and rows["body_text"]["n_absent"] == "0"
    # n_distinct 是**本份导出内**的去重数（不是 mm-stats 的全表读数）：CLI 产出的
    # codebook 里这四个数逐位对得上。`n_distinct` 恒写 0 ⇒ 前三条同时红。
    assert rows["body_text"]["n_distinct"] == "4"        # 多行正文 / "" / 普通正文 / 182 行
    assert rows["voteup_count"]["n_distinct"] == "4"     # 5 / 0 / 9 / 3
    assert rows["updated_at"]["n_distinct"] == "1"       # 只有 999 那一行有这个键
    assert rows["excerpt"]["n_distinct"] == "0"          # 整列 null：null 不参与去重
    # 三种空**各一个数**，而且它们不是同一个数
    assert (rows["excerpt"]["n_null"], rows["updated_at"]["n_absent"],
            rows["body_text"]["n_blank"]) == ("4", "3", "1")


def test_codebook_six_note_rules_are_exact() -> None:
    """**X4**：那六条人话逐字生成（全 null / 缺键 / 空串 ≥30% / mixed / all_null / 无）。

    # 红：把 `n_null == n_rows` 写成 `> 0` ⇒「整列都是 null」那句会打到 `follower_count`
    #     这一列上（1 个 null、3 行都有这个键）——那是一句**假话**，而真库
    #     `user.follower_count` 就是 39/1139 的形状（review M4：这条以前恒真，因为夹具
    #     里只有"全 null"的列，这一支根本走不到）；
    # 红：少一条规则 ⇒ 那一行的 note 是空（而"没有一句人话"正是 codebook 失职）；
    # 红：`n_distinct` 恒写 0 ⇒ 下面四个非零读数（3 / 2 / 2 / 2）全红。
    """
    rows = [
        {"all_null": None, "absent": 1, "blank": "", "mixed": 1, "flag": True,
         "follower_count": 39},
        {"all_null": None, "absent": 2, "blank": "", "mixed": "x", "flag": False,
         "follower_count": None},
        {"all_null": None, "blank": "有内容", "mixed": 2, "flag": True,
         "follower_count": 7},
    ]
    columns = ("all_null", "absent", "blank", "mixed", "flag", "follower_count")
    codebook = exports.build_codebook(rows, columns, kind="article", declared=columns)
    by_column = {row["column"]: row for row in codebook}

    assert by_column["all_null"]["note"] == exports.NOTE_ALL_NULL
    assert by_column["all_null"]["n_null"] == 3 and by_column["all_null"]["n_distinct"] == 0
    assert by_column["absent"]["note"] == "这 1 行没有这个键（与 null 不同：键不存在）"
    assert by_column["absent"]["n_absent"] == 1
    assert by_column["blank"]["note"].startswith("空串占 66.7%")
    assert by_column["mixed"]["note"] == exports.NOTE_MIXED
    assert by_column["mixed"]["json_type"] == "mixed"
    assert by_column["flag"]["note"] == "" and by_column["flag"]["json_type"] == "bool"

    # ── 「部分为 null」的列：**两个方向**都钉 ────────────────────────────────────
    # 只钉"全 null 有那句话"是不够的（把规则改成 `n_null > 0` 时它照样有）；只钉
    # "部分 null 没有那句话"也不够（把整条规则删掉都满足）。两半必须同时在。
    partial = by_column["follower_count"]
    assert (partial["n_rows"], partial["n_present"], partial["n_null"]) == (3, 3, 1), partial
    assert "整列都是 null" not in partial["note"], partial["note"]
    assert partial["note"] != by_column["all_null"]["note"]
    assert partial["note"] == "", "1/3 缺失既不是「从没填过」、也够不上空串 30%：无话可说"
    assert "整列都是 null" in by_column["all_null"]["note"]
    assert by_column["all_null"]["n_null"] == by_column["all_null"]["n_rows"] == 3

    # ── n_distinct 断**精确值**（以前只断过 `== 0` 的两处 ⇒ 恒写 0 也全绿） ─────────
    assert by_column["mixed"]["n_distinct"] == 3            # 1 / "x" / 2
    assert by_column["blank"]["n_distinct"] == 2            # "" / "有内容"
    assert by_column["flag"]["n_distinct"] == 2             # True / False
    assert by_column["absent"]["n_distinct"] == 2           # 1 / 2（缺键那行没有值）
    assert by_column["follower_count"]["n_distinct"] == 2   # 39 / 7（null 不参与去重）

    empty = exports.build_codebook([], ("x",), kind="comment", declared=("x",))
    assert empty[0]["json_type"] == "all_null"
    assert empty[0]["note"] == "", "0 行时不许说「整列都是 null：从没被填过」"
    assert empty[0]["n_rows"] == 0 and empty[0]["n_distinct"] == 0


def test_n_distinct_counts_real_values_per_column() -> None:
    """**X4b / P1-2**：`n_distinct` 断**精确值**——真库 `user.gender` ⇒ 3、`answer.is_collapsed` ⇒ 2。

    行形状照真库：`user.gender` 是 int 的 0/1/2，另有 39 个 null 在 1139 行里（null **不**
    是一种取值）；`answer.is_collapsed` 是 0/1 的 int；本份导出行数超过 `N_DISTINCT_LIMIT`
    时写 `—` 并说"太大不算"（不是 0，也不是静默省略）。

    # 红：`n_distinct` 恒写 0（review M10：这条以前恒真——旧断言只断过 `== 0` 的两处）
    #     ⇒ 下面每一个非零读数都红；
    # 红：把 null 也丢进去重的 set ⇒ `gender` 变 4 种（不是 3）。
    """
    users = [
        {"src_id": "a" * 32, "gender": 1, "url_token": "alice"},
        {"src_id": "b" * 32, "gender": 2, "url_token": "bob"},
        {"src_id": "c" * 32, "gender": 0, "url_token": "carol"},
        {"src_id": "d" * 32, "gender": None, "url_token": "dave"},
    ]
    columns = ("src_id", "gender", "url_token")
    by_column = {row["column"]: row
                 for row in exports.build_codebook(users, columns, kind="user",
                                                   declared=columns)}
    assert by_column["gender"]["n_null"] == 1
    assert by_column["gender"]["n_distinct"] == 3, by_column["gender"]     # 0 / 1 / 2
    assert by_column["src_id"]["n_distinct"] == 4
    assert by_column["url_token"]["n_distinct"] == 4

    answers = [{"is_collapsed": 0}, {"is_collapsed": 1}, {}, {"is_collapsed": 1}]
    by_column = {row["column"]: row
                 for row in exports.build_codebook(answers, ("is_collapsed",),
                                                   kind="answer",
                                                   declared=("is_collapsed",))}
    assert by_column["is_collapsed"]["n_distinct"] == 2, by_column["is_collapsed"]
    assert by_column["is_collapsed"]["n_absent"] == 1

    too_big = [{"x": index} for index in range(exports.N_DISTINCT_LIMIT + 1)]
    row = exports.build_codebook(too_big, ("x",), kind="comment", declared=("x",))[0]
    assert row["n_distinct"] == "—", row
    assert "太大不算" in row["note"], row


# ================================================================ X5 / E11：字节闸

def test_the_byte_gate_writes_nothing_not_even_a_tmp_file(world: World) -> None:
    """**X5 / E11**：序列化后超上限 ⇒ 3、目标目录零文件、零 `.tmp`。

    # 红：先写盘再算大小 ⇒ 目标目录里已经有文件；
    # 红：失败留临时文件 ⇒ 下面的 `.tmp` 断言红。
    """
    code, out, err = world.run("--kind", "answer", "--max-bytes", "100")
    assert code == 3, (code, out, err)
    assert "要写" in err and "上限 100" in err, err
    target = world.out()
    assert not target.exists() or list(target.iterdir()) == []
    assert list(world.tmp.rglob("*.tmp")) == []


# ================================================================ X6 / E9：零行

def test_a_zero_row_kind_writes_the_bundle_but_not_a_row_segment(world: World) -> None:
    """**X6 / E9**：`--kind comment`（这一类零行）⇒ 0、三件套照写、盘上不多出空段文件。

    # 红：不判 `live_rows(kind) == 0` 就调 `all_rows` ⇒ `_rows_of` 懒建出
    #     0 字节的 `comment.rows`（`mm-info` 的 R3 是同一个洞）。
    """
    before = sorted(path.name for path in world.store.iterdir())
    code, out, err = world.run("--kind", "comment")
    assert code == 0, (code, err)
    after = sorted(path.name for path in world.store.iterdir())
    assert after == before, "导出零行的类不该在库目录里多建文件"
    assert not (world.store / "comment.rows").exists()

    bundle = world.bundle()
    assert len(bundle) == 3, bundle
    data = _data_file(world.out())
    assert data.stat().st_size == 0
    manifest = world.manifest()
    assert manifest["counts"]["rows"] == 0
    assert _stage(manifest["funnel"], "导出") == 0
    codebook = _csv_rows(next(world.out().glob("*.codebook.csv")))
    assert codebook[0] == list(exports.CODEBOOK_FIELDS)
    assert len(codebook) - 1 == len(world.manifest()["source"]["columns"])
    assert _records(data) == []


# ================================================================ X7：排序键 / X8：时间

def test_rows_are_ordered_by_numeric_id_not_by_string(world: World) -> None:
    """**X7**：`999 < 1001`（数字序），字符串主键（user 的 hex）排在数字之后。

    # 红：用 `str` 排序 ⇒ `1001` 排到 `999` 前面（用户看到的是"顺序乱了"，
    #     不是"排序方式不同"）。
    """
    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    ids = [record["src_id"] for record in _records(_data_file(world.out()))]
    assert ids == [999, 1001, 1002, 1003], ids

    code, _out, err = world.run("--kind", "user", out="users")
    assert code == 0, (code, err)
    users = [record["src_id"] for record in _records(_data_file(world.out("users")))]
    assert users == ["a" * 32, "b" * 32], users


def test_time_columns_are_double_written_through_cli_fmt_time(world: World) -> None:
    """**X8**：`created_at` 保 int，`created_at_sh` 是 `cli._fmt_time` 的形态（含 +08:00）。

    # 红：少了 `+08:00` ⇒ 同一个串会被读成 UTC，整整差 8 小时，而且没有别的判据会红。
    """
    from sentidb import cli

    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    record = {item["src_id"]: item for item in _records(_data_file(world.out()))}[999]
    assert record["created_at"] == 1690000000 and isinstance(record["created_at"], int)
    assert record["created_at_sh"] == cli._fmt_time(1690000000)
    assert record["created_at_sh"].endswith("+08:00"), record["created_at_sh"]

    code, _out, _err = world.run("--kind", "answer", "--format", "csv", out="csv")
    header = _csv_rows(_data_file(world.out("csv")))[0]
    assert "created_at_sh" in header and "updated_at_sh" in header, header
    assert "created_at" in header


# ================================================================ E13：body_html

def test_body_html_is_off_by_default_and_its_delta_is_measured(world: World) -> None:
    """**E13**：默认不带 `body_html`；`--with-html` 后**恰好**大出那些值的字节。

    # 红：默认带上 ⇒ 文件按 body_html 的量级膨胀（下面"默认没有它"的断言红）；
    # 红：`--with-html` 不生效 ⇒ 两个文件逐字节相同。
    """
    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    default_bytes = _data_file(world.out()).read_bytes()
    assert b'"body_html"' not in default_bytes

    code, _out, err = world.run("--kind", "answer", "--with-html", out="html")
    assert code == 0, (code, err)
    html_bytes = _data_file(world.out("html")).read_bytes()
    assert b'"body_html"' in html_bytes

    # 差额 == 每行把那一个键去掉之后的 JSONL 字节差（用 json.dumps 独立算，
    # 不照抄实现；按 UTF-8 字节数算——中文一格 3 字节）
    records = _records(_data_file(world.out("html")))
    expected = 0
    for record in records:
        if "body_html" in record:
            without = {key: value for key, value in record.items() if key != "body_html"}
            expected += (len(json.dumps(record, ensure_ascii=False, sort_keys=True).encode())
                         - len(json.dumps(without, ensure_ascii=False, sort_keys=True).encode()))
    assert len(html_bytes) - len(default_bytes) == expected

    # 把 body_html 删掉重序列化 == 默认那份（差额**只**来自这一列）
    stripped = []
    for record in records:
        record = dict(record)
        record.pop("body_html", None)
        stripped.append(exports._json_text(record))
    assert ("\n".join(stripped) + "\n").encode("utf-8") == default_bytes

    manifest = world.manifest("html")
    assert manifest["counts"]["bytes"] == len(html_bytes)


# ================================================================ E14：向量

def test_vector_encodings_round_trip_against_the_engine(world: World) -> None:
    """**E14**：f32b64 解出 512/8 维浮点与 `get_vector` 逐元素一致；text 能被 `float()`。

    # 红：大端打包 / 维度写死 512 ⇒ 解出来的维度或值不对。
    """
    code, _out, err = world.run("--kind", "answer", "--columns", "src_id",
                                "--vectors", "f32b64", out="f32")
    assert code == 0, (code, err)
    records = {record["src_id"]: record
               for record in _records(_data_file(world.out("f32")))}
    store = MultiModelStore(world.store)
    try:
        dimension = store.vector_space_dim
        for src_id, record in records.items():
            raw = base64.b64decode(record["vector_b64"])
            assert len(raw) == dimension * 4, (src_id, len(raw), dimension)
            unpacked = struct.unpack(f"<{dimension}f", raw)
            expected = store.get_vector(EntityKey("answer", src_id))
            assert max(abs(a - b) for a, b in zip(unpacked, expected)) < 1e-6
    finally:
        store.close()

    code, _out, err = world.run("--kind", "answer", "--columns", "src_id",
                                "--vectors", "text", out="txt")
    assert code == 0, (code, err)
    for record in _records(_data_file(world.out("txt"))):
        values = [float(part) for part in record["vector"].split(",")]
        assert len(values) == DIM


# ================================================================ 硬线 4：manifest

def test_manifest_as_of_is_a_number_and_every_number_comes_from_the_engine(
        world: World, monkeypatch) -> None:
    """**硬线 4（as_of 是数字）/ E16（不调 mm-stats）**。

    # 红：`as_of` 写成 `"head"` ⇒ 数据类型断言红（而那样写明天仍然"对"，
    #     数据却已经变了——最坏的一种对）；
    # 红：图省事把 `mm-stats --json`（1.07 MB / 209 ms）塞进 manifest ⇒ spy 红。
    """
    def boom(*_args, **_kwargs):        # pragma: no cover - 只在实现改坏时执行
        raise AssertionError("mm-export 不许调 mm-stats")
    monkeypatch.setattr("sentidb.cli._cmd_mm_stats", boom, raising=False)

    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    manifest = world.manifest()
    store = MultiModelStore(world.store, recover="report")
    try:
        assert type(manifest["store"]["as_of"]) is int, type(manifest["store"]["as_of"])
        assert manifest["store"]["as_of"] == store.head
        assert manifest["store"]["head"] == store.head
        assert manifest["store"]["store_id"] == appdb.store_id(world.store)
        assert manifest["store"]["vector_dim"] == store.vector_space_dim
        assert manifest["store"]["embedding"] == store.embedding_recorded
    finally:
        store.close()
    assert manifest["format"] == exports.EXPORT_FORMAT
    assert manifest["source"]["kinds"] == ["answer"]
    assert manifest["source"]["stable_order"] is True
    assert manifest["counts"]["rows"] == 4
    assert manifest["counts"]["columns"] == len(manifest["source"]["columns"])


def test_every_file_sha256_matches_the_bytes_on_disk(world: World) -> None:
    """**硬线 5**：manifest 的 `files[]` 逐文件与盘上字节、sha256 一致。

    # 红：先写盘后算摘要 / 把 generated_at 写进数据文件 ⇒ sha256 对不上；
    # 红：manifest 把自己也列进去 ⇒ 两次导出的 manifest 永远不同（这里断"不算自己"）。
    """
    import hashlib

    code, _out, err = world.run("--kind", "answer", "--format", "csv")
    assert code == 0, (code, err)
    manifest = world.manifest()
    listed = {entry["name"]: entry for entry in manifest["files"]}
    assert set(listed) == {name for name in world.bundle()
                           if not name.endswith(".manifest.json")}, listed
    for name, entry in listed.items():
        data = (world.out() / name).read_bytes()
        assert entry["bytes"] == len(data), name
        assert entry["sha256"] == hashlib.sha256(data).hexdigest(), name
    assert manifest["counts"]["bytes"] == listed[_data_file(world.out()).name]["bytes"]


# ================================================================ E3：跨进程逐字节

def test_two_processes_produce_the_same_bytes(world: World) -> None:
    """**E3**：同一库、同一参数在**两个子进程**里跑两次 ⇒ 数据与 codebook 的 sha256 相同。

    # 红：顺序来自 `set` 迭代 / 字符串序排 id / 把 `generated_at` 写进数据文件
    #     ⇒ 两份 sha256 不同。**必须跨进程**：同进程测时 dict 插入序会让它假绿。
    """
    def once(name: str) -> tuple[bytes, bytes, int]:
        result = subprocess.run(
            [sys.executable, "-m", "sentidb.cli", "mm-export",
             "--store", str(world.store), "--app-db", str(world.app_db),
             "--out", str(world.tmp / name), "--kind", "answer", "--format", "csv"],
            cwd=str(REPO), capture_output=True, text=True)
        out = world.tmp / name
        data = _data_file(out).read_bytes()
        codebook = next(out.glob("*.codebook.csv")).read_bytes()
        return data, codebook, result.returncode

    first, first_codebook, first_code = once("p1")
    second, second_codebook, second_code = once("p2")
    assert (first_code, second_code) == (0, 0)
    assert first == second
    assert first_codebook == second_codebook


# ================================================================ E4 / Y1 / Y2：--at

def test_at_pins_the_old_head_after_a_new_commit(world: World) -> None:
    """**E4 / Y1（硬线）**：导出 --at 旧head → 提交一条新行 → 再 --at 旧head 逐字节相同。

    # 红：实现忽略 `--at`、直接走 `all_rows`（永远读当前）⇒ 第二份 sha256 变了。
    """
    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    before = _data_file(world.out()).read_bytes()
    old_head = world.manifest()["store"]["head"]

    store = MultiModelStore(world.store, embedding=HashingEmbedding(dim=DIM))
    store.put(EntityKey("answer", 3000), row={
        "src_id": 3000, "body_text": "导出之后才提交的一行", "created_at": 1700000000,
    }, vector=ALPHA)
    new_head = store.head
    store.close()
    assert new_head == old_head + 1, (old_head, new_head)

    code, _out, err = world.run("--kind", "answer", "--at", str(old_head), out="again")
    assert code == 0, (code, err)
    after = _data_file(world.out("again")).read_bytes()
    assert after == before, "旧版本的数据在库又提交一笔之后必须逐字节不变"

    code, _out, err = world.run("--kind", "answer", "--at", str(new_head), out="new")
    assert code == 0, (code, err)
    assert _data_file(world.out("new")).read_bytes() != before


def test_at_head_equals_no_at_and_out_of_range_is_usage_error(world: World) -> None:
    """**E5 / Y2**：`--at head` 与不给 `--at` 逐字节相同；越界 ⇒ 3 并带真实版本号。

    # 红：越界悄悄夹到 head ⇒ 数据文件与 head 那份相同（下面 rc 断言红）；
    # 红：`--at 0` 被当成"没给" ⇒ manifest 的 as_of 变成 head（断言红）。
    """
    store = MultiModelStore(world.store, recover="report")
    try:
        head = store.head
    finally:
        store.close()

    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    plain = _data_file(world.out()).read_bytes()

    code, _out, err = world.run("--kind", "answer", "--at", str(head), out="head")
    assert code == 0, (code, err)
    assert _data_file(world.out("head")).read_bytes() == plain

    code, _out, err = world.run("--kind", "answer", "--at", str(head + 1), out="over")
    assert code == 3, (code, err)
    assert str(head) in err and "--at" in err, err
    assert not world.out("over").exists()

    code, _out, err = world.run("--kind", "answer", "--at", "0", out="zero")
    assert code == 0, (code, err)
    assert "第 0 版" in err, err
    assert world.manifest("zero")["store"]["as_of"] == 0
    assert world.manifest("zero")["counts"]["rows"] == 0


# ================================================================ E7 / E8 / Y3 / Y4：名单与墓碑

def test_tombstones_are_counted_and_are_missing_from_an_id_list(world: World) -> None:
    """**E7 / Y4**：墓碑数 == 提交行数 − 活行；那条 id 不出现在数据里，名单里当缺失。

    # 红：「墓碑」那层写死 0 ⇒ 下面的等式红；
    # 红：`--from-ids` 不判 `get_row(...) is None` ⇒ 墓碑 id 被导成一行空。
    """
    code, _out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    manifest = world.manifest()
    store = MultiModelStore(world.store, recover="report")
    try:
        expected = store.rows_in("answer") - store.live_rows("answer")
    finally:
        store.close()
    assert expected == 1
    assert _stage(manifest["funnel"], "墓碑") == expected
    ids = [record["src_id"] for record in _records(_data_file(world.out()))]
    assert 2000 not in ids

    id_file = world.tmp / "tombstone.txt"
    id_file.write_text("2000\n", encoding="utf-8")
    code, _out, err = world.run("--from-ids", str(id_file), out="tomb")
    assert code == 3, (code, err)
    assert "2000" in err, err


def test_from_ids_partial_failure_stops_by_default_and_records_with_allow_missing(
        world: World) -> None:
    """**E8 / Y3**：5 个 id 里 3 有 2 无 ⇒ 默认 3、目标目录零文件、消息列出**两个** id；
    `--allow-missing` ⇒ 0、3 行、manifest 的 `missing.ids` 恰好那两个。

    # 红：默认吞掉缺失（0 + 3 行）⇒ 少了 2 条却看不出来。
    """
    id_file = world.tmp / "ids.txt"
    id_file.write_text("1002\n1001\n404\n505\n1003\n", encoding="utf-8")

    code, _out, err = world.run("--from-ids", str(id_file), out="missing")
    assert code == 3, (code, err)
    assert "404" in err and "505" in err, err
    assert not world.out("missing").exists() or list(world.out("missing").iterdir()) == []

    code, _out, err = world.run("--from-ids", str(id_file), "--allow-missing",
                                out="allowed")
    assert code == 0, (code, err)
    manifest = world.manifest("allowed")
    assert manifest["missing"] == {"n": 2, "ids": ["404", "505"]}
    assert manifest["counts"]["rows"] == 3
    assert _stage(manifest["funnel"], "缺失") == 2
    # 名单顺序保序
    assert [record["src_id"] for record in _records(_data_file(world.out("allowed")))] \
        == [1002, 1001, 1003]


def test_a_bare_id_that_exists_in_two_kinds_is_refused_not_guessed(world: World) -> None:
    """`999` 同时是 answer 与 pin ⇒ 裸编号**不猜**（两套身份空间，猜错不会报错）。

    # 红：按 store.kinds() 顺序取第一个命中的 ⇒ 导出成功，但可能是另一个身份的行。
    """
    id_file = world.tmp / "ambiguous.txt"
    id_file.write_text("999\n", encoding="utf-8")
    code, _out, err = world.run("--from-ids", str(id_file), out="amb")
    assert code == 3, (code, err)
    assert "999" in err and "answer" in err and "pin" in err, err

    id_file.write_text("answer/999\npin/999\n", encoding="utf-8")
    code, _out, err = world.run("--from-ids", str(id_file), out="typed")
    assert code == 0, (code, err)
    kinds = [record["kind"] for record in _records(_data_file(world.out("typed")))]
    assert kinds == ["answer", "pin"], kinds


# ================================================================ E15：漏斗不说谎

def test_query_funnel_comes_from_the_hybrid_result_not_from_len_rows(world: World) -> None:
    """**E15**：`--from-query` 的漏斗 == `HybridResult` 自带的 `plan` / `work` / `len`。

    # 红：用 `len(rows)` 反推每一层 ⇒ 五层恒等（一条恒真判据），下面逐项比对红。
    """
    statement_text = ('FIND answer FOLLOWING "alice" SIMILAR "第一行 数据库" '
                      "WHERE voteup_count > 0 TOP 5")
    statement_file = world.tmp / "q.mmq"
    statement_file.write_text(statement_text, encoding="utf-8")

    store = MultiModelStore(world.store, embedding=HashingEmbedding(dim=DIM))
    try:
        result = parse_query(statement_text).run(store)
        expected = {
            "图遍历节点": result.work["graph_nodes"],
            "关系侧候选": result.plan.m_rows,
            "向量活行": result.plan.n_live,
            "真打分": result.work["vector_scored"],
            "返回": len(result),
        }
    finally:
        store.close()
    assert expected["关系侧候选"] == 2, expected       # 999 与 1003（voteup > 0 且是 bob 的）
    assert expected["真打分"] >= expected["关系侧候选"], expected
    assert expected["向量活行"] != expected["返回"], \
        f"夹具要让五层不相等，否则判据恒真：{expected}"

    code, _out, err = world.run("--from-query", str(statement_file),
                                "--embedding", "hash")
    assert code == 0, (code, err)
    manifest = world.manifest()
    actual = {stage["stage"]: stage["n"] for stage in manifest["funnel"]}
    for stage, value in expected.items():
        assert actual[stage] == value, (stage, actual, expected)
    assert manifest["source"]["stable_order"] is False
    assert manifest["source"]["query"] == str(statement_file)
    assert (world.out() / next(iter([name for name in world.bundle()
                                     if name.endswith(".query.mmq")]))).read_text(
        encoding="utf-8") == statement_text


def test_the_workspace_filter_is_a_number_in_the_funnel(world: World) -> None:
    """**E15（区过滤那一层）**：区里只有 1 条成员 ⇒ 漏斗「区过滤」= 返回 − 1，不是 0。

    # 红：`_filter_to_workspace` 丢掉 7 条而不吭声（正是设计稿点名的"静默"）；
    # 红：漏斗「区过滤」写死 0 ⇒ 导出的数据集只剩 1 条而没有任何地方说丢过。
    """
    statement_text = ('FIND answer FOLLOWING "alice" SIMILAR "第一行 数据库" '
                      "WHERE voteup_count > 0 TOP 5")
    statement_file = world.tmp / "q.mmq"
    statement_file.write_text(statement_text, encoding="utf-8")

    store = MultiModelStore(world.store, recover="report")
    try:
        head = store.head
    finally:
        store.close()
    store_id = appdb.store_id(world.store)
    conn = appdb.connect(world.app_db)
    try:
        ws_id = appdb.create_workspace(conn, world.admin, "只看一条",
                                       store_id=store_id)
        appdb.set_member(conn, ws_id, "answer", "999", "add",
                         at_seq=head, store_head=head, store_id=store_id)
        conn.commit()
        appdb.set_current_workspace(conn, world.admin, ws_id)
        conn.commit()
    finally:
        conn.close()

    code, _out, err = world.run("--from-query", str(statement_file),
                                "--embedding", "hash")
    assert code == 0, (code, err)
    manifest = world.manifest()
    assert _stage(manifest["funnel"], "返回") == 2
    assert _stage(manifest["funnel"], "区过滤") == 1
    assert manifest["counts"]["rows"] == 1
    assert _stage(manifest["funnel"], "导出") == 1
    assert manifest["source"]["workspace"] is not None


def test_the_workspace_filter_is_a_number_on_the_kind_and_ids_paths(
        tmp_path, capsys, monkeypatch) -> None:
    """**E15（区过滤那一层，`--kind` 与 `--from-ids` 两条路）**：真库读数是
    `活行 84 → 区过滤 83 → 导出 1`（`mm-export --kind answer --workspace ws_5fd9dedf`）。

    区里只有 1 个成员 ⇒ 这一层 = 进来的 − 1，**两条路都必须报这个数**。以前只有
    `--from-query` 断过区过滤（那条走 `cli._filter_to_workspace`），而 `--kind` /
    `--from-ids` 走 `exports._filter_rows`——把后者丢掉的条数写成 0（review M8），
    28 条判据全绿，于是这两条路的"丢了几条"可以是假的。

    # 红：`_filter_rows` 把丢弃数记成 0（或干脆不记这一层）⇒ `区过滤 == 83` 与
    #     `counts.rows == 1` 同时红；
    # 红：这两条路不接 `--workspace`（成员集恒 `None`）⇒ 导出 84 行、区过滤 0，红；
    # 红：不给 `--workspace` 时也过滤 ⇒ 反方向那条对照红（"没问区"与"问了、丢 83 条"可分）。
    """
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    store_path = tmp_path / "mm84"
    store = loader.create_multimodel_store(store_path,
                                           embedding=HashingEmbedding(dim=DIM))
    try:
        # 真库 `--kind answer` 的活行数是 84：一批一次提交（`put_many`），逐条 `put`
        # 会白付 84 次提交点。
        store.put_many([
            PutOp(EntityKey("answer", 1000 + index), {
                "src_id": 1000 + index, "author_id": "b" * 32, "question_id": 7,
                "body_text": f"第 {index} 条正文", "created_at": 1690000000 + index,
            }, ALPHA)
            for index in range(84)])
        head = int(store.head)
    finally:
        store.close()

    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)
    store_id = appdb.store_id(store_path)
    conn = appdb.connect(app_db)
    try:
        ws_id = appdb.create_workspace(conn, admin, "只看一条", store_id=store_id)
        appdb.set_member(conn, ws_id, "answer", "1000", "add",
                         at_seq=head, store_head=head, store_id=store_id)
        conn.commit()
    finally:
        conn.close()

    def run(name: str, *extra: str) -> tuple[int, str]:
        code = main(["mm-export", "--store", str(store_path), "--app-db", str(app_db),
                     "--out", str(tmp_path / name), *extra])
        return code, capsys.readouterr().err

    # ① `--kind`：活行 84 → 区过滤 83 → 导出 1
    code, err = run("kinds", "--kind", "answer", "--workspace", ws_id)
    assert code == 0, (code, err)
    manifest = json.loads(next((tmp_path / "kinds").glob("*.manifest.json"))
                          .read_text("utf-8"))
    assert _stage(manifest["funnel"], "活行") == 84
    assert _stage(manifest["funnel"], "区过滤") == 83, manifest["funnel"]
    assert _stage(manifest["funnel"], "limit") == 0
    assert _stage(manifest["funnel"], "导出") == 1
    assert manifest["counts"]["rows"] == 1
    assert manifest["source"]["workspace"] == ws_id
    assert [record["src_id"] for record in _records(_data_file(tmp_path / "kinds"))] \
        == [1000]

    # ② `--from-ids`：名单 84 → 区过滤 83 → 导出 1（同一条 `_filter_rows`，另一条路）
    id_file = tmp_path / "ids84.txt"
    id_file.write_text("\n".join(str(1000 + index) for index in range(84)) + "\n",
                       encoding="utf-8")
    code, err = run("ids", "--from-ids", str(id_file), "--workspace", ws_id)
    assert code == 0, (code, err)
    manifest = json.loads(next((tmp_path / "ids").glob("*.manifest.json"))
                          .read_text("utf-8"))
    assert _stage(manifest["funnel"], "名单") == 84
    assert _stage(manifest["funnel"], "缺失") == 0
    assert _stage(manifest["funnel"], "区过滤") == 83, manifest["funnel"]
    assert _stage(manifest["funnel"], "导出") == 1
    assert manifest["counts"]["rows"] == 1

    # ③ 反方向：不给 `--workspace` ⇒ 区过滤 0、导出 84（"没问区"不许被写成"丢了 0 条"的
    #    那种 0，也不许反过来把全库当成一个区）
    code, err = run("all", "--kind", "answer")
    assert code == 0, (code, err)
    manifest = json.loads(next((tmp_path / "all").glob("*.manifest.json"))
                          .read_text("utf-8"))
    assert _stage(manifest["funnel"], "区过滤") == 0
    assert _stage(manifest["funnel"], "导出") == 84
    assert manifest["counts"]["rows"] == 84
    assert manifest["source"]["workspace"] is None


# ================================================================ E12 / Y6：列选择

def test_columns_keep_the_given_order_and_unknown_columns_are_refused(world: World) -> None:
    """**E12 / Y6**：`--columns src_id,body_text` ⇒ 表头恰好这两列且顺序如给出；
    未知列 ⇒ 3 并列出该类的列（**绝不静默忽略**）。

    # 红：静默忽略未知列 ⇒ 表头少一列却没人报；
    # 红：表头按 schema 顺序重排 ⇒ 顺序断言红。
    """
    code, _out, err = world.run("--kind", "answer", "--format", "csv",
                                "--columns", "src_id,body_text")
    assert code == 0, (code, err)
    header = _csv_rows(_data_file(world.out()))[0]
    assert header == ["src_id", "body_text"], header

    code, _out, err = world.run("--kind", "answer", "--columns", "src_id,nosuch",
                                out="bad")
    assert code == 3, (code, err)
    assert "nosuch" in err and "src_id" in err, err
    assert not world.out("bad").exists()


# ================================================================ Y7 / --out：目录语义

def test_force_only_replaces_the_bundle_and_never_wipes_the_directory(
        world: World, monkeypatch) -> None:
    """**Y7**：目标目录里先放一份手稿，`--force` 之后它**还在**、内容不变。

    # 红：把 `--force` 写成 `rmtree`（那是 `mm-snapshot` 的语义，不是导出）。
    """
    target = world.out("mine")
    target.mkdir()
    manuscript = target / "我的稿子.md"
    manuscript.write_text("上一版手稿", encoding="utf-8")
    monkeypatch.setattr(exports, "_stamp", lambda now=None: "20260101-0000")

    code, _out, err = world.run("--kind", "answer", "--force", out="mine")
    assert code == 0, (code, err)
    assert manuscript.read_text(encoding="utf-8") == "上一版手稿"
    assert len(world.bundle("mine")) == 4          # 手稿 + 三件套
    # 同名三件套已存在、没 --force ⇒ 3，并列出是哪几个
    code, _out, err = world.run("--kind", "answer", out="mine")
    assert code == 3, (code, err)
    assert "manifest.json" in err or "codebook" in err, err


def test_out_that_is_a_file_is_a_usage_error(world: World) -> None:
    """`--out` 指向一个已存在的文件 ⇒ **3**（不是 `FileExistsError` 穿出去）。

    # 红：不判 `is_dir()` ⇒ 开库后 `mkdir` 抛 `FileExistsError`，用户看到的是一个
    #     traceback，且库里已经被开过一遍。
    """
    target = world.tmp / "a-file"
    target.write_text("x", encoding="utf-8")
    code, _out, err = world.run("--kind", "answer", out="a-file")
    assert code == 3, (code, err)
    assert "不是一个目录" in err, err


def test_an_empty_library_still_writes_the_three_pieces(tmp_path, capsys, monkeypatch) -> None:
    """**E9（空库那一格）**：`head=0` 的库 ⇒ 0、`AS OF 0`、三件套照写、manifest rows 0。

    # 红：把"0 行"当成"没给 --at"顺手读 head，或零行时还去 `all_rows`（会在空库上
    #     懒建 0 字节行段）⇒ 下面的文件清单 / manifest 断言红。
    """
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    store_path = tmp_path / "empty-mm"
    loader.create_multimodel_store(store_path,
                                   embedding=HashingEmbedding(dim=DIM)).close()
    app_db = tmp_path / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)
    before = sorted(path.name for path in store_path.iterdir())

    code = main(["mm-export", "--store", str(store_path), "--app-db", str(app_db),
                 "--out", str(tmp_path / "out"), "--kind", "answer"])
    assert code == 0, capsys.readouterr()
    after = sorted(path.name for path in store_path.iterdir())
    assert after == before, "空库导出不许在库目录里多建文件"

    out = tmp_path / "out"
    manifest = json.loads(next(out.glob("*.manifest.json")).read_text("utf-8"))
    assert manifest["store"]["as_of"] == 0 and manifest["store"]["head"] == 0
    assert manifest["counts"]["rows"] == 0
    assert _stage(manifest["funnel"], "活行") == 0
    assert _data_file(out).stat().st_size == 0
    assert len(list(out.iterdir())) == 3


def test_multiple_kinds_follow_the_order_given_on_the_command_line(world: World) -> None:
    """**§3.5**：kind 之间的顺序 = **命令行给出的顺序**（不是 `store.kinds()` 的声明序）。

    # 红：用 `store.kinds()` 的顺序排 ⇒ `--kind pin --kind answer` 的第一条变成 answer。
    """
    code, _out, err = world.run("--kind", "pin", "--kind", "answer")
    assert code == 0, (code, err)
    kinds = [record["kind"] for record in _records(_data_file(world.out()))]
    assert kinds == ["pin", "answer", "answer", "answer", "answer"], kinds
    assert world.manifest()["source"]["kinds"] == ["pin", "answer"]

    code, _out, err = world.run("--kind", "answer", "--kind", "pin", out="reversed")
    assert code == 0, (code, err)
    kinds = [record["kind"] for record in _records(_data_file(world.out("reversed")))]
    assert kinds == ["answer", "answer", "answer", "answer", "pin"], kinds


def test_no_bom_turns_the_bom_off_for_both_csv_files(world: World) -> None:
    """**`--no-bom`**：数据 CSV 与 codebook 都不带 BOM（缺省带）。

    # 红：`--no-bom` 不生效（两处都用缺省值）⇒ 首三字节断言红。
    """
    code, _out, err = world.run("--kind", "answer", "--format", "csv", "--no-bom")
    assert code == 0, (code, err)
    for path in world.out().iterdir():
        if path.suffix == ".csv":
            data = path.read_bytes()
            assert not data.startswith(b"\xef\xbb\xbf"), path.name
            assert data.startswith(b"kind,"), data[:20]
        else:
            assert not path.read_bytes().startswith(b"\xef\xbb\xbf"), path.name


# ================================================================ 人话：输出里不许出现机器标识

def test_the_human_output_has_no_machine_tokens(world: World) -> None:
    """命令输出可见文本 0 命中禁项（`--参数` 之外）：Markdown 星号 / 反引号 /
    行首 `#` / `D-\\d+` / `spec §` / `ws_id` / `as_of` / `store_id` / `app.db` /
    `kind` / `src_id` / `seq` / `digest` / `min_voteup` / epoch 形态的 10 位数字。

    # 红：把 `store_id 35925e8f8a17` / `AS OF 2` 这类设计稿里的机器形态原样打出来。
    """
    code, out, err = world.run("--kind", "answer")
    assert code == 0, (code, err)
    banned = [r"\*\*", r"`", r"(?m)^#", r"D-\d+", r"spec §", r"\bws_id\b",
              r"\bas_of\b", r"\bstore_id\b", r"\bapp\.db\b", r"\bkind\b",
              r"\bsrc_id\b", r"\bseq\b", r"\bdigest\b", r"\bmin_voteup\b"]
    for pattern in banned:
        assert re.search(pattern, out) is None, (pattern, out)
    for line in out.splitlines():
        if "sha256" in line:
            continue
        assert re.search(r"\b\d{10,}\b", line) is None, line
    assert "目标：" in out and "取数：" in out and "写：" in out


# ================================================================ 其余用法错误

def test_usage_errors_are_exit_code_three(world: World) -> None:
    """来源三选一 / 未知 kind / 语句语法错：都落 **3**，且消息说清下一步。

    # 红：来源两个都给时"用哪个"变成猜的；未知 kind 落到引擎的 ValueError（1）；
    # 红：QuerySyntaxError 原样穿出 `main()` ⇒ 1（设计稿要求 3）。
    """
    code, _out, err = world.run(out="none")
    assert code == 3 and "恰好给一个" in err, (code, err)

    code, _out, err = world.run("--kind", "answer", "--from-ids", "x", out="two")
    assert code == 3 and "恰好给一个" in err, (code, err)

    code, _out, err = world.run("--kind", "nosuch", out="bad")
    assert code == 3 and "nosuch" in err and "answer" in err, (code, err)

    statement_file = world.tmp / "bad.mmq"
    statement_file.write_text("FIND answer FOLLOWING", encoding="utf-8")
    code, _out, err = world.run("--from-query", str(statement_file),
                                "--embedding", "hash", out="syntax")
    assert code == 3, (code, err)
    assert "FOLLOWING" in err, err
