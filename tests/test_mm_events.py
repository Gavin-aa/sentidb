"""`mm-events` / `mm-timeline` 的判据（spec `05-events.md` §6 的 E-1 … E-7）。

## 这组判据在钉什么

* **E-1（主判据）**：同一份库跑两次 ⇒ 事件数与每个事件的**成员集合**逐条相同。这条是
  T4（事件不落库、纯派生）唯一能判定的表述。红的样子：拿 `random` 或顺序不稳的输入喂
  `add_document` ⇒ 两次的划分不同（CFTree 的吸收/分裂依赖插入序）。
  这里既断**同一进程跑两次**，也断**两个独立进程**（后者才抓得到 `hash()` 顺序一类的
  跨进程不确定性——`PYTHONHASHSEED` 每个进程不同）。
* **E-2**：默认只吃 `answer` / `article` / `pin`。造一条 `user` 与一条 `question`：
  默认跑 ⇒ 它们**不在**事件里；`--kind question` 跑 ⇒ 它在（**正控制**：没有这一半，
  "不在"可以只是因为候选一条都没进来，那是恒真）。
* **E-3**：有向量没时间 ⇒ 输出含「跳过 1 条：没有时间」，**不许静默丢**。
* **E-4**：两版实体（两版向量明显不同）⇒ 用的是**最新活版本**（成员关系跟着新向量走），
  输出带 `version_seq`（`@vN` / `版本` 列），且那个数取自 `history_of` 的实测值。
* **E-5**：只读——`head`、`audit` 行数、库目录文件集合（连大小）跑前跑后不变。
* **E-6**：`--since 2026-03-12 --until 2026-03-12` 只含那一自然日（上海），输出标明时区。
* **E-7**：空库 ⇒ 0，且教下一步（不是错误）。

## D-88 之后的六条：聚类语义从「CF 半径」换成「余弦相似度图 + 连通分量」

用户实测的根因是**参数语义**：bge 向量是单位长度 ⇒ CF 半径 r 等价于 `cos ≥ 1 - r²/2`，
r=0.5 就要求 0.875（只聚近似重复），r=1.2 又塌成一个事件（532 条全并）。这几条判据钉的是
**新语义**本身，而不是某个实现细节：

* **E-N1**（真库）：0.72 下那三组真话题各成一个事件。断的是"存在一个 ≥10 条的事件，
  成员摘要里有 ≥3/4 共用同一个关键词"——**不写死条数**（写死了就是在钉某次运行的快照）。
* **E-N2**：方向。`--similarity 0.85` 的事件数 **>** `0.65` 的（越大越严 ⇒ 越大事件越多）。
  改前那一版是**反的**（半径越大越松），所以这条在旧实现上必然红。
* **E-N3**：连通分量是**图的属性**，不是输入的属性。用一条链（1~2 = 0.8、2~3 = 0.8、
  1~3 = 0.28）证明两件事：① 打乱输入顺序分组逐组相同；② 1 与 3 只能靠"连边"并起来
  （0.28 远低于 0.72）——那是"话题"而不是"近似重复"。
* **E-N4**：`--threshold` 是**隐藏别名**（老脚本别断），映射到 `--similarity` 并打一行
  改名提示（**stderr**，一条）。
* **E-N5**：候选 > 5000 ⇒ **3**，且**不建相似度图**（用 spy 证明它提前返回；O(n²) 不许
  静默降级成"随便聚一下"）。
* **E-N6**：0 候选（有行但没有向量）⇒ 0，且教下一步——别退化成"崩"或"静默 0 事件"。

## 夹具覆盖真库难点（D-84）

正文是**多行**、正文里含 `--`、正文/标题是**空值**——三条都在主库夹具里，并由
`test_d84_hard_content_stays_on_one_line` 钉住（换行会把表格的一行拆成多行，而按行定位
列的读数会静默错位；`--` 走的是 argparse 的坑）。
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from sentidb import appdb
from sentidb import cli as cli_module
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.mmcmd import events as events_module
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

#: 夹具库的向量维度（小到能手工写出"明显不同"的向量）。
DIM = 4

#: 展示层唯一时区（与 cli 同一个对象：没有 tzdata 时它是固定 +08:00 的退路）。
SHANGHAI = cli_module._SHANGHAI

#: 每个 kind 的"正文列"（摘要优先从这里取）。
TEXT_COLUMN = {"answer": "body_text", "article": "title", "pin": "body_text",
               "question": "title", "comment": "body_text", "user": "name"}

#: `created_at` 缺失的哨兵（`None` 也是合法的"没有时间"，不能拿它当"没传"）。
_MISSING = object()

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 夹具与小工具


def _epoch(year: int, month: int, day: int, hour: int = 0, minute: int = 0,
           second: int = 0) -> int:
    """上海时区的某个时刻 → 秒级时间戳（**按上海算**；按 UTC 算会整体差 8 小时）。"""
    return int(datetime(year, month, day, hour, minute, second,
                        tzinfo=SHANGHAI).timestamp())


def _new_store(path: Path) -> MultiModelStore:
    """一个真的多模型库（模式取自装载器：`article` / `pin` 都有 `created_at`）。"""
    return loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))


def _entity(store, kind, src_id, *, vector, created_at=_MISSING, text=None, **columns):
    """写一条内容：行 + 向量（一次 `put` = 一次提交 = 一个版本）。"""
    row = dict(columns)
    if created_at is not _MISSING:
        row["created_at"] = int(created_at)
    if text is not None:
        row[TEXT_COLUMN[kind]] = text
    store.put(EntityKey(kind, src_id), row=row or None,
              vector=[float(value) for value in vector])


@pytest.fixture
def cli(capsys, monkeypatch):
    """`main(argv) -> (code, stdout, stderr)`；顺带把两个环境变量清干净。"""
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str) -> tuple[int, str, str]:
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


class Env:
    """一个 `app.db`（alice=admin）+ 一个"登录到某个库"的动作。"""

    def __init__(self, app_db: Path, admin: int, cli) -> None:
        self.app_db = app_db
        self.admin = admin
        self.cli = cli

    def login(self, store: Path):
        """真的写一份 session（走 `appdb` 的 API：`mm-login` 会打字，会污染输出断言）。"""
        for other in appdb.session_principals(self.app_db):
            if other != self.admin:
                appdb.delete_session(self.app_db, other)
        return appdb.write_session(self.app_db, self.admin, store=store)

    def audit_rows(self) -> int:
        connection = sqlite3.connect(self.app_db)
        try:
            return int(connection.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        finally:
            connection.close()

    def run(self, command: str, store: Path, *extra: str) -> tuple[int, str, str]:
        """跑一条命令（先把它登录到这个库上：session 绑定 `--store`）。"""
        self.login(store)
        return self.cli(command, "--store", str(store), "--app-db", str(self.app_db),
                        *extra)


@pytest.fixture
def env(tmp_path, cli) -> Env:
    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    return Env(app_db=app_db, admin=admin, cli=cli)


@pytest.fixture
def library(tmp_path) -> Path:
    """主库：三个簇（3 条 / 2 条 / 1 条）+ 一条 `user` + 一条 `question`。

    内容故意带上真库的三个难点（D-84）：**多行正文**、正文含 `--`、**空值**正文/标题。
    """
    store = _new_store(tmp_path / "library")
    day = _epoch(2026, 3, 12, 9, 0, 0)
    # 簇 A：三条同向量的回答
    _entity(store, "answer", 101, vector=[1, 0, 0, 0], created_at=day,
            text="地震发生时先躲到结实的桌子下。\n护住头颈，等主震过去再撤离。\n"
                 "别乘电梯——这条是多行正文。")
    _entity(store, "answer", 102, vector=[1, 0, 0, 0], created_at=day + 60,
            text="震级 7.0 -- 官方通报 -- 详见 https://example.com/--/notice")
    _entity(store, "answer", 103, vector=[1, 0, 0, 0], created_at=day + 120, text="")
    # 簇 B：两条同向量的文章（跨两天 ⇒ 时间线两个桶；第二条是空值正文）
    _entity(store, "article", 201, vector=[0, 1, 0, 0],
            created_at=_epoch(2026, 3, 12, 12, 0, 0), text="台风登陆前的 24 小时")
    _entity(store, "article", 202, vector=[0, 1, 0, 0],
            created_at=_epoch(2026, 3, 13, 9, 0, 0), text="", excerpt="")
    # 簇 C：一条钉
    _entity(store, "pin", 301, vector=[0, 0, 1, 0],
            created_at=_epoch(2026, 3, 14, 8, 0, 0), text="同城活动清单")
    # 默认**不该**进来的两种：人（没有向量）与容器题（有向量、有正文、有 created_at）
    store.put_row(EntityKey("user", "88" * 16),
                  {"url_token": "someone", "name": "someone", "headline": "",
                   "follower_count": 0, "answer_count": 0})
    _entity(store, "question", 9001, vector=[0, 0, 0, 1], created_at=day,
            text="这是一个容器题（不该被当成内容）")
    store.close()
    return tmp_path / "library"


def _json_of(out: str) -> dict:
    """`--json` 的输出必须整体可解析（D-67：`--json` ⇒ 只有 JSON）。"""
    return json.loads(out)


def _members(event: dict) -> set[str]:
    return {f"{member['kind']}/{member['src_id']}" for member in event["members"]}


def _signature(payload: dict) -> list[tuple[int, tuple[str, ...]]]:
    """事件的**可比较签名**：成员数 + 排序后的成员集合（不含 event_id）。"""
    return [(event["size"], tuple(sorted(_members(event))))
            for event in payload["events"]]


def _member_of(payload: dict) -> dict[str, dict]:
    """成员标识 → 它所在的事件（判"某两条在不在同一个事件"用）。"""
    return {label: event for event in payload["events"] for label in _members(event)}


def _detail_rows(out: str) -> list[list[str]]:
    """把时间线的**明细表**解析成 `[[时间, kind, 编号, 版本, 摘要], …]`。

    `_table` 的列间是 2 个以上空格（最后一列不补空格），所以按"两个以上空格"切是稳的
    ——按固定下标切会被列宽随数据变化的补空格搞错位。
    """
    rows: list[list[str]] = []
    in_detail = False
    for line in out.splitlines():
        if "条明细" in line:
            in_detail = True
            continue
        if not in_detail:
            continue
        if line.startswith("#") or line.startswith("时间"):
            continue
        if not line.strip():
            continue
        rows.append([cell for cell in re.split(r"\s{2,}", line.strip()) if cell != ""])
    return rows


# ---------------------------------------------------------------- E-1


def test_e1_the_same_library_twice_gives_the_same_events(env, library, tmp_path):
    """E-1（主判据）：同一份库跑两次 ⇒ 事件数与每个事件的成员集合**逐条相同**。

    两半都断：① 同一进程内的两次（逐字节输出）；② 两个**独立进程**（`PYTHONHASHSEED`
    不同 ⇒ 任何"靠 `set`/`dict` 的哈希序定序"的实现都会在这里分叉）。
    """
    code1, out1, err1 = env.run("mm-events", library)
    code2, out2, err2 = env.run("mm-events", library)
    assert (code1, err1) == (0, ""), f"第一次没跑通：{code1} / {err1}"
    assert (code1, out1) == (code2, out2), "同一份库跑两次的输出不同（可重放被破坏）"

    _, first, _ = env.run("mm-events", library, "--json")
    _, second, _ = env.run("mm-events", library, "--json")
    payload_first, payload_second = _json_of(first), _json_of(second)
    assert payload_first["event_count"] == payload_second["event_count"]
    assert _signature(payload_first) == _signature(payload_second), (
        "两次的成员集合不同：\n第一次 {}\n第二次 {}".format(
            _signature(payload_first), _signature(payload_second)))
    # 非恒真：真的聚出了不止一个事件，且其中一个大于 1 条（否则"逐条相同"是空话）
    assert payload_first["event_count"] >= 2
    assert max(size for size, _membership in _signature(payload_first)) >= 2

    # ② 两个独立进程（**不同的 PYTHONHASHSEED**：任何靠 set/dict 哈希序定序的实现都会分叉）
    cross = [_run_in_subprocess(library, env.app_db, seed) for seed in (1, 2)]
    assert cross[0] == cross[1], (
        "两个独立进程的成员集合不同（说明结果依赖了进程级的不稳定顺序）：\n"
        f"第一次 {cross[0]}\n第二次 {cross[1]}")
    assert cross[0] == _signature(payload_first), (
        f"独立进程与进程内的结果不同：\n进程内 {_signature(payload_first)}\n进程 {cross[0]}")


def _run_in_subprocess(store: Path, app_db: Path,
                       seed: int) -> list[tuple[int, tuple[str, ...]]]:
    """在**另一个 Python 进程**里跑 `mm-events --json`，返回事件的签名。

    环境变量里显式带 `PYTHONPATH=<repo>/src`（pytest 的 `pythonpath` 只作用于本进程）
    与不同的 `PYTHONHASHSEED`（跨进程哈希序不同的来源）。
    """
    script = (
        "import sys\n"
        "from sentidb.cli import main\n"
        "sys.exit(main(['mm-events', '--store', %r, '--app-db', %r, '--json']))\n"
        % (str(store), str(app_db)))
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src"),
                   "PYTHONHASHSEED": str(seed)}
    completed = subprocess.run([sys.executable, "-c", script], capture_output=True,
                               text=True, env=environment, cwd=str(ROOT), check=False,
                               encoding="utf-8")
    assert completed.returncode == 0, (
        f"子进程没跑通：{completed.returncode}\nstdout={completed.stdout}\n"
        f"stderr={completed.stderr}")
    return _signature(_json_of(completed.stdout))


# ---------------------------------------------------------------- E-2


def test_e2_the_default_kind_set_is_answer_article_pin(env, library):
    """E-2：默认只吃 `answer`/`article`/`pin`；`user` 与 `question` **不在**事件里。

    正控制：同一条 `question` 在 `--kind question` 下**必须**出现——否则"不在"可以只是
    "候选一条都没进来"（恒真）。
    """
    code, out, err = env.run("mm-events", library)
    assert (code, err) == (0, ""), f"默认跑没通：{code} / {err}"
    assert "user/88" not in out, f"user（人不是内容）进了事件：\n{out}"
    assert "question/9001" not in out, f"question（容器）进了事件：\n{out}"
    assert "候选：6 条" in out, f"默认候选数不对（应为 3 答案 + 2 文章 + 1 钉）：\n{out}"

    # 正控制：点名要 question 时它必须出现（证明确实是"默认集合"在排除它）
    code_q, out_q, err_q = env.run("mm-events", library, "--kind", "question")
    assert (code_q, err_q) == (0, ""), f"--kind question 没通：{code_q} / {err_q}"
    assert "question/9001" in out_q, f"--kind 覆盖失效（question 仍然没进来）：\n{out_q}"
    assert "候选：1 条" in out_q, f"--kind question 的候选数不对：\n{out_q}"

    # `user` 不可向量化：点名要它时**每个都算"没有向量"**，不是崩、也不是静默丢
    code_u, out_u, err_u = env.run("mm-events", library, "--kind", "user")
    assert (code_u, err_u) == (0, ""), f"--kind user 不该崩：{code_u} / {err_u}"
    assert "跳过 1 条：没有向量" in out_u, f"user 没有向量这件事没被数出来：\n{out_u}"

    # spec 的语法是 `[--kind K …]`：一次给多个与重复多次必须**等价**
    _, out_multi, err_multi = env.run("mm-events", library, "--kind", "answer", "pin")
    _, out_repeat, err_repeat = env.run("mm-events", library, "--kind", "answer",
                                        "--kind", "pin")
    assert (out_multi, err_multi) == (out_repeat, err_repeat), (
        "`--kind answer pin` 与 `--kind answer --kind pin` 不等价：\n"
        f"{out_multi}\n---\n{out_repeat}\n---\n{err_multi}{err_repeat}")
    assert "候选：4 条" in out_multi, f"answer+pin 的候选数不对（3+1）：\n{out_multi}"


# ---------------------------------------------------------------- E-3


def test_e3_a_document_without_a_timestamp_is_counted_not_dropped(env, tmp_path):
    """E-3：有向量没时间 ⇒ 「跳过 1 条：没有时间」（**不许静默丢**）。"""
    store = _new_store(tmp_path / "skips")
    day = _epoch(2026, 3, 12, 9)
    _entity(store, "answer", 1, vector=[1, 0, 0, 0], created_at=day, text="有时间")
    _entity(store, "answer", 2, vector=[1, 0, 0, 0], created_at=day + 60, text="也有时间")
    _entity(store, "answer", 3, vector=[1, 0, 0, 0], text="有向量，但没有 created_at")
    store.close()
    path = tmp_path / "skips"

    code, out, err = env.run("mm-events", path)
    assert (code, err) == (0, ""), f"没跑通：{code} / {err}"
    assert "跳过 1 条：没有时间" in out, f"跳过没有被数出来（静默丢了）：\n{out}"
    assert "候选：2 条" in out, f"候选数不对（缺时间的应被排除）：\n{out}"

    _, payload_text, _ = env.run("mm-events", path, "--json")
    payload = _json_of(payload_text)
    assert payload["skipped"]["no_time"] == 1 and payload["skipped"]["total"] == 1, (
        f"JSON 里的跳过计数不对：{payload['skipped']}")
    assert payload["candidate_count"] == 2


# ---------------------------------------------------------------- E-4


def test_e4_the_latest_live_version_is_used_and_shown(env, tmp_path):
    """E-4：两版实体 ⇒ 用**最新活版本**的向量，且输出带 `version_seq`。

    两版向量**明显不同**（正交），所以"用了哪一版"是可观察的：用旧版会跟 2/3/4 一组，
    用新版会**单独成组**。`version_seq` 的期望值从 `history_of` 现取（不写死 2）。
    """
    store = _new_store(tmp_path / "versions")
    day = _epoch(2026, 3, 12, 9)
    _entity(store, "answer", 1, vector=[1, 0, 0, 0], created_at=day, text="第一版")
    for offset, src in enumerate((2, 3, 4), start=1):
        _entity(store, "answer", src, vector=[1, 0, 0, 0], created_at=day + offset * 60,
                text="和老向量同向")
    # 第二版：向量换成正交方向（明显不同的那一版）
    _entity(store, "answer", 1, vector=[0, 1, 0, 0], created_at=day + 600,
            text="第二版（向量完全不同）")
    store.close()
    path = tmp_path / "versions"

    # **先断"用了哪一版"**（语义），再断"版本可见"（展示）：顺序反过来的话，
    # 一个"用旧版向量"的实现会先撞上"代表 id 里没有 version_seq"——那条消息说的是
    # 展示缺失，而真正的原因已经变成"聚错了组"，诊断价值差一档。
    code, out, err = env.run("mm-events", path)
    assert (code, err) == (0, ""), f"没跑通：{code} / {err}"

    _, payload_text, _ = env.run("mm-events", path, "--json")
    payload = _json_of(payload_text)
    by_member = _member_of(payload)
    assert set(_members(by_member["answer/1"])) == {"answer/1"}, (
        "用的是**旧版**向量（answer/1 跟同向的 2/3/4 聚到了一起）：\n"
        f"{_members(by_member['answer/1'])}")
    assert _members(by_member["answer/2"]) == {"answer/2", "answer/3", "answer/4"}

    expected = _latest_live_version(path, "answer", 1)
    seen = {f"{m['kind']}/{m['src_id']}": m["version_seq"]
            for event in payload["events"] for m in event["members"]}
    assert seen["answer/1"] == expected, (
        f"version_seq 不是最新活版本的值：输出 {seen['answer/1']} / 实测 {expected}")
    assert "answer/1@v" in out, f"版本号没出现在代表 id 上（T3 不可见）：\n{out}"
    assert f"answer/1@v{expected}" in out, (
        f"代表 id 上写死的版本号与实测不符（应为 @v{expected}）：\n{out}")

    # 时间线也带版本（同一份读数、同一个口径）
    _, timeline_text, _ = env.run("mm-timeline", path, "--limit", "20")
    timeline_rows = _detail_rows(timeline_text)
    seen_in_timeline = {row[2]: row[3] for row in timeline_rows}
    assert seen_in_timeline.get("1") == f"v{expected}", (
        f"时间线里 answer/1 的版本列不对（应为 v{expected}）：{seen_in_timeline}")


def _latest_live_version(store_path: Path, kind: str, src_id) -> int:
    """实测：这一条实体**最新活版本**的 `seq`（口径与 `mm-history` 的 `version_seq` 相同）。"""
    store = MultiModelStore(store_path, recover="report")
    try:
        versions = store.history_of(EntityKey(kind, src_id))
        live = [version for version in versions if version.dead_seq is None]
        assert live, f"{kind}/{src_id} 一个活版本都没有（夹具坏了）"
        return max(version.seq for version in live)
    finally:
        store.close()


# ---------------------------------------------------------------- E-5


def _library_shape(path: Path) -> list[tuple[str, int]]:
    """库目录的**文件集合与大小**（递归；子目录也算）——"跑完一个字节都没动"的读数。"""
    return sorted((str(item.relative_to(path)), item.stat().st_size)
                  for item in path.rglob("*") if item.is_file())


def test_e5_events_do_not_touch_the_library_or_the_audit_log(env, library):
    """E-5：只读——`head`、`audit` 行数、库目录文件集合（连大小）跑前跑后不变。

    **`--kind comment` 是这一条的承重件**：`comment` 在这个库里声明过、却从来没有行段。
    普通句柄读它会懒造一个 0 字节的 `comment.rows`（`_rows_of` 是 `create=not p.exists()`，
    这正是 `mm-info` 的 R3 那个洞），而 `recover="report"` 的 `_AbsentRowSegment` 只回答
    "0 行"、不建文件。少跑这一趟的话，"只读"就只剩下"这段代码里没写 `put`"——那不是读数。
    """
    before_files = _library_shape(library)
    before_audit = env.audit_rows()
    before_head = _head_of(library)

    assert env.run("mm-events", library)[0] == 0
    assert env.run("mm-timeline", library)[0] == 0
    assert env.run("mm-events", library, "--json")[0] == 0
    # 声明过但从来没有行段的 kind（见 docstring）
    assert env.run("mm-events", library, "--kind", "comment")[0] == 0
    assert env.run("mm-timeline", library, "--kind", "comment")[0] == 0

    assert _head_of(library) == before_head, "head 变了：这条命令不是只读"
    assert env.audit_rows() == before_audit, "audit 行数变了：只读命令写了审计"
    after_files = _library_shape(library)
    assert after_files == before_files, (
        "库目录的文件集合/大小变了（事件不该落盘）：\n"
        f"多出来的：{sorted(set(after_files) - set(before_files))}\n"
        f"少掉的：{sorted(set(before_files) - set(after_files))}")


def _head_of(path: Path) -> int:
    store = MultiModelStore(path, recover="report")
    try:
        return int(store.head)
    finally:
        store.close()


# ---------------------------------------------------------------- E-6


def test_e6_the_timeline_window_is_a_shanghai_natural_day(env, tmp_path):
    """E-6：`--since 2026-03-12 --until 2026-03-12` ⇒ 只含那一自然日（上海），且标明时区。"""
    store = _new_store(tmp_path / "window")
    edges = {
        11: _epoch(2026, 3, 11, 23, 59, 59),     # 前一天最后一秒（不在窗口里）
        12: _epoch(2026, 3, 12, 0, 0, 0),        # 当天第一秒（在）
        13: _epoch(2026, 3, 12, 23, 59, 59),     # 当天最后一秒（在）
        14: _epoch(2026, 3, 13, 0, 0, 0),        # 次日第一秒（不在）
    }
    for src, seconds in edges.items():
        _entity(store, "answer", src, vector=[1, 0, 0, 0], created_at=seconds,
                text=f"边界 {src}")
    store.close()
    path = tmp_path / "window"

    code, out, err = env.run("mm-timeline", path, "--since", "2026-03-12",
                             "--until", "2026-03-12", "--limit", "10")
    assert (code, err) == (0, ""), f"没跑通：{code} / {err}"
    assert "Asia/Shanghai" in out, f"输出没标明时区：\n{out}"
    rows = _detail_rows(out)
    assert [row[2] for row in rows] == ["12", "13"], (
        f"上海自然日 2026-03-12 的边界不对（只该含 12 号零点与 23:59:59）：\n"
        f"{[row[:2] for row in rows]}\n{out}")
    assert {row[0][:10] for row in rows} == {"2026-03-12"}, (
        f"明细里混进了别的自然日：{[row[0] for row in rows]}\n{out}")
    assert "窗口外 2 条" in out, f"窗口外的条数没报出来：\n{out}"
    assert re.search(r"^2026-03-12\s+▇+ 2 条$", out, re.MULTILINE), (
        f"桶计数不对（应只有 2026-03-12 一个桶、2 条）：\n{out}")
    assert "2026-03-13" not in out.split("按天计数", 1)[1].split("明细", 1)[0], (
        f"窗口外的那天出现在了桶列表里：\n{out}")

    # 倒置的窗口 ⇒ 3（用法错误，不是"这段时间没有数据"）
    code_bad, out_bad, err_bad = env.run("mm-timeline", path, "--since", "2026-03-13",
                                         "--until", "2026-03-12")
    assert code_bad == 3, f"倒置窗口的退出码不是 3：{code_bad} / {out_bad} / {err_bad}"
    assert "晚于" in err_bad, f"倒置窗口的错误消息没说清原因：{err_bad}"


# ---------------------------------------------------------------- E-7


def test_e7_an_empty_library_is_success_with_the_next_step(env, tmp_path):
    """E-7：空库 ⇒ 0，且教下一步（"这个库里还没有可聚成事件的内容"），不是错误。"""
    store = _new_store(tmp_path / "empty")
    store.close()
    path = tmp_path / "empty"

    code, out, err = env.run("mm-events", path)
    assert code == 0, f"空库不该非 0：{code} / {err}"
    assert err == ""
    assert "事件数：0 个" in out, f"空库的事件数没打出来：\n{out}"
    assert "这个库里还没有可聚成事件的内容" in out, f"空库没给出原因：\n{out}"
    assert "mm-import" in out or "mm-corpus-add" in out, f"空库没教下一步：\n{out}"

    code_t, out_t, err_t = env.run("mm-timeline", path)
    assert (code_t, err_t) == (0, ""), f"空库的时间线不该失败：{code_t} / {err_t}"
    assert "0 个桶" in out_t, f"空库的时间线没给出「0 个桶」这个形状：\n{out_t}"
    assert "mm-import" in out_t, f"空库的时间线没教下一步：\n{out_t}"


# ---------------------------------------------------------------- 退出码与参数（spec §5）


@pytest.mark.parametrize("extra, reason", [
    (("--similarity", "0"), "相似度 0"),
    (("--similarity", "-0.5"), "负相似度"),
    (("--similarity", "1.5"), "相似度 > 1"),
    (("--similarity", "nan"), "相似度 NaN"),
    (("--threshold", "0"), "旧名 --threshold 也走同一条校验（0）"),
    (("--threshold", "1.5"), "旧名 --threshold 也走同一条校验（>1）"),
    (("--kind", "nope"), "不存在的 kind"),
    (("--limit", "0"), "limit 0"),
])
def test_bad_arguments_are_usage_errors(env, library, extra, reason):
    """`--similarity` 不在 (0,1] / kind 不存在 / `--limit` < 1 ⇒ **3**（不是 1、不是崩）。

    旧名 `--threshold` 也必须走**同一条**校验：它是别名，不是另一套语义（否则"老脚本别断"
    就变成"老脚本能跑但参数含义没人管"）。
    """
    code, out, err = env.run("mm-events", library, *extra)
    assert code == 3, f"{reason} 的退出码不是 3：{code} / {out} / {err}"
    assert "用法错误" in err, f"{reason} 没走用法错误那条出口：{err}"


def test_a_bad_date_is_a_usage_error(env, library):
    """日期写得不是 `YYYY-MM-DD` ⇒ 3，并说清格式（不是"这段时间没有数据"）。"""
    code, out, err = env.run("mm-timeline", library, "--since", "2026/03/12")
    assert code == 3, f"坏日期的退出码不是 3：{code} / {out} / {err}"
    assert "YYYY-MM-DD" in err, f"错误消息没给出格式：{err}"


def test_a_missing_store_is_a_data_error(env, tmp_path):
    """`--store` 指向不存在的路径 ⇒ **1**（数据状态，不是用法错误；D-52 ②）。"""
    code, out, err = env.run("mm-events", tmp_path / "nope")
    assert code == 1, f"不存在的库应落 1：{code} / {out} / {err}"
    assert "store 不存在" in err


# ---------------------------------------------------------------- D-84（夹具难点）


def test_d84_hard_content_stays_on_one_line(env, library):
    """D-84：多行正文 / 正文含 `--` / 空值——**一行一条**，空值写占位而不是空串。

    换行会把表格的一行拆成多行，而"按行定位列"的读数会因此静默错位；`--` 如果在参数
    位置上会被 argparse 吃掉（这里是正文，必须原样出来）。
    """
    code, out, err = env.run("mm-timeline", library, "--limit", "20")
    assert (code, err) == (0, ""), f"没跑通：{code} / {err}"
    rows = _detail_rows(out)
    assert len(rows) == 6, f"明细行数不对（6 条内容各一行）：\n{rows}\n{out}"
    assert all(len(row) == 5 for row in rows), f"列数不对（被换行拆了？）：{rows}"
    text = "\n".join(row[4] for row in rows)
    assert "地震发生时先躲到结实的桌子下。" in text, f"多行正文的第一行没出来：\n{text}"
    assert "别乘电梯" in text, f"多行正文的后续行没被抹平进同一行：\n{text}"
    assert "官方通报" in text and "--" in text, f"正文里的 `--` 被吃掉了：\n{text}"
    assert "（无摘要）" in text, f"空值正文没有占位：\n{text}"

    # 事件那一侧：多行正文不会把事件行拆开
    code_e, out_e, err_e = env.run("mm-events", library)
    assert (code_e, err_e) == (0, ""), f"mm-events 没跑通：{code_e} / {err_e}"
    event_lines = [line for line in out_e.splitlines() if line.startswith("事件 ")]
    assert len(event_lines) == 3, f"事件行数不对（3 个事件各一行）：\n{out_e}"


# ---------------------------------------------------------------- D-88：相似度图 + 连通分量
#
# 这六条钉的是**新的聚类语义**（`--similarity`：两条内容的余弦相似度 ≥ 它就算同一个事件，
# 越大越严），不是某个实现细节。改前那一版（CF-tree / 半径）在这六条上**全是红的**：
# E-N1（只聚近似重复）、E-N2（方向反）、E-N3（没有"连通分量"这个概念）、E-N4（没有改名、
# 参数还不叫 `--similarity`）、E-N5（没有规模闸）、E-N6（回显的还是引擎配置）。页面那条
# E-N7 也在改前红（参数名与默认值都不对）。

#: 真库（语义向量库：532 条有正文、616 条活向量）。`_scratch/` 不进仓 ⇒ 别的机器上**跳过**。
REAL_STORE = ROOT / "_scratch" / "bge" / "mm"
REAL_APP_DB = ROOT / "_scratch" / "bge" / "app.db"

#: 真库不在就没有读数可断——**跳过**，不是红（判据不该因为"这台机器没那份工作库"而挂）。
needs_real_library = pytest.mark.skipif(
    not (REAL_STORE / "commit.json").is_file() or not REAL_APP_DB.is_file(),
    reason="真库 _scratch/bge/mm 不在本机（那是工作库，不进仓）")

#: 三组真话题的**关键词**。**不写死条数**：写死了就是钉某次运行的快照，而话题的规模会随
#: 库长大；这里断的是"存在一个 ≥10 条的事件，且成员摘要里 ≥3/4 共用同一个词"。
TOPIC_KEYWORDS = (
    ("灯", "无主灯 / 618 吸顶灯 / 1 分钟搞定全屋灯光"),
    ("虚拟", "虚拟信用卡 / 订阅 ChatGPT"),
    ("制氧机", "家用制氧机 / 老人用制氧机"),
)

#: 一个事件要算"话题"而不是"偶然两条撞上"的最小规模。
TOPIC_MIN_SIZE = 10


def _summaries(path: Path) -> dict[tuple[str, str], str]:
    """`(kind, src_id 文本)` → 摘要，**与命令输出用的同一个** `_summary_of`。

    摘要不放进 `--json`（那是读数，不是渲染），所以判据在测试这一侧读同一份行、走同一个
    取文本列的规则——否则"事件里有灯"会变成"我以为的摘要里有灯"。
    """
    store = MultiModelStore(path, recover="report")
    try:
        table: dict[tuple[str, str], str] = {}
        for kind in store.kinds():
            for key, row in store.all_rows(kind):
                table[(kind, str(key.src_id))] = events_module._summary_of(row)
        return table
    finally:
        store.close()


def _topic_events(payload: dict, summaries: dict[tuple[str, str], str]) -> dict[str, dict]:
    """三组真话题各自命中的事件（找不到的那一组不在返回值里——由调用方断）。"""
    found: dict[str, dict] = {}
    for keyword, _label in TOPIC_KEYWORDS:
        for event in payload["events"]:
            if event["size"] < TOPIC_MIN_SIZE:
                continue
            hit = sum(1 for member in event["members"]
                      if keyword in summaries.get((member["kind"], str(member["src_id"])), ""))
            if hit >= event["size"] * 3 / 4:
                found[keyword] = event
                break
    return found


# ---------------------------------------------------------------- E-N1


@needs_real_library
def test_en1_the_three_real_topics_are_one_event_each(env):
    """E-N1（真库）：0.72 下那三组话题各聚成一个事件（成员 ≥ 10、摘要共用同一个词）。

    改前的红样子（CF-tree，r=0.5 等价 `cos ≥ 0.875`，实测）：最大事件 12 条（一批近乎同文
    的「徽章佩戴留念」），而灯具 / 虚拟卡 / 制氧机三组话题最多只剩 3 条（制氧机那三条），
    另有 3 条吸顶灯散成 2+2 —— 远远不到"一个话题该有的 10+ 条" ⇒ 三组关键词一个都命中不了，
    失败消息里会列出最大的几个事件到底都是些什么。
    """
    code, out, err = env.run("mm-events", REAL_STORE, "--json")
    assert code == 0, f"真库没跑通：{code} / {err}"
    payload = _json_of(out)
    assert payload["candidate_count"] >= 500, (
        f"真库的候选数不对（应 ≥500，实测 {payload['candidate_count']}）：判据大概跑错了库")
    assert payload["event_count"] > 50, (
        f"全部挤在一起了：{payload['candidate_count']} 条只切出 "
        f"{payload['event_count']} 个事件")
    assert payload["events"][0]["size"] < payload["candidate_count"] / 4, (
        f"最大事件 {payload['events'][0]['size']} 条——接近全库，那不是话题是塌缩")

    summaries = _summaries(REAL_STORE)
    found = _topic_events(payload, summaries)
    if len(found) != len(TOPIC_KEYWORDS):
        biggest = payload["events"][:5]
        detail = "\n".join(
            f"  事件 {event['size']} 条：" + "、".join(
                summaries.get((member["kind"], str(member["src_id"])), "")[:26]
                for member in event["members"][:3])
            for event in biggest)
        missing = [label for keyword, label in TOPIC_KEYWORDS if keyword not in found]
        pytest.fail(f"这几组话题没聚成一个事件：{missing}\n最大的几个事件是：\n{detail}")
    for keyword, label in TOPIC_KEYWORDS:
        assert found[keyword]["size"] >= TOPIC_MIN_SIZE, (keyword, label, found[keyword]["size"])


# ---------------------------------------------------------------- E-N2


@needs_real_library
def test_en2_more_similarity_means_more_events(env):
    """E-N2（方向）：`--similarity` 越大越严 ⇒ 0.85 的事件数 **>** 0.65 的事件数。

    改前那一版的方向是**反的**（`--threshold` 是 CF 半径，越大越松）：0.85 ⇒ 更少的事件。
    这条判据不依赖任何阈值内部实现，只断用户能看见的那个单调性。
    """
    code_strict, out_strict, err_strict = env.run("mm-events", REAL_STORE,
                                                  "--similarity", "0.85", "--json")
    code_loose, out_loose, err_loose = env.run("mm-events", REAL_STORE,
                                               "--similarity", "0.65", "--json")
    assert (code_strict, code_loose) == (0, 0), (
        f"两次都没跑通：0.85 ⇒ {code_strict} / 0.65 ⇒ {code_loose}\n{err_strict}{err_loose}")
    strict = _json_of(out_strict)
    loose = _json_of(out_loose)
    assert strict["event_count"] > loose["event_count"], (
        f"方向反了：--similarity 0.85 ⇒ {strict['event_count']} 个事件，"
        f"0.65 ⇒ {loose['event_count']} 个（越大越严 ⇒ 越大事件越多）")
    # 非恒真：两次都在同一个候选集上跑、而且松的那次**确实**把更多东西并起来了
    assert strict["candidate_count"] == loose["candidate_count"]
    assert loose["events"][0]["size"] > strict["events"][0]["size"], (
        "0.65 的最大事件没有比 0.85 的更大：那说明阈值根本没进聚类")


# ---------------------------------------------------------------- E-N3


def _chain_candidates() -> list[events_module._Candidate]:
    """一条**链**：1~2 = 0.8、2~3 = 0.8、1~3 = 0.28，另加一条正交的 4。

    只有"连边 + 连通分量"才会把 1 和 3 并进同一个事件（0.28 远低于任何工作阈值）；
    任何"两两比对"或"最近质心"的实现都会把 3 留在外面。这就是"话题"与"近似重复"的差。
    """
    vectors = {
        1: (1.0, 0.0, 0.0, 0.0),
        2: (0.8, 0.6, 0.0, 0.0),
        3: (0.28, 0.96, 0.0, 0.0),
        4: (0.0, 0.0, 1.0, 0.0),
    }
    return [events_module._Candidate(kind="answer", src_id=100 + src, created_at=float(src),
                                     vector=vector)
            for src, vector in vectors.items()]


def _labels(groups) -> list[tuple[str, ...]]:
    """分组 → 可比较的签名（每组一个排序后的元组，再逐组排序）。

    ⚠️ 不拿 `frozenset` 当签名：`sorted()` 对它用的是**真子集**偏序，排出来的顺序不是
    全序——两次"同样的分组"可能因为输入顺序不同而排成不同次序，那条判据就会假红。
    """
    return sorted(tuple(sorted(f"{member.kind}/{member.src_id}" for member in group))
                  for group in groups)


def _groups_of(result) -> list:
    """`_similarity_components` 的返回 → 组列表（`{事件号: 成员}` 与"组列表"两种形态都收）。

    判据只关心**分组**，不关心它被包成 dict 还是 list——那是实现细节，钉它只会让下一次
    重构白改一遍判据，而"逐组相同"这件事一点没变强。
    """
    return list(result.values()) if isinstance(result, dict) else list(result)


def _graph_cluster(candidates, similarity):
    """调新的聚类入口；**它不在就断言红**（而不是 `AttributeError` 崩掉）。

    为什么值得这一层：`AttributeError` 与"断言失败"读起来差一档——前者像"测试写错了"，
    后者像"实现没做到"。判据要红在**行为**上，不要红在"找不到这个名字"上。
    """
    function = getattr(events_module, "_similarity_components", None)
    assert function is not None, (
        "mmcmd.events 里没有 _similarity_components：聚类还是 CF-tree（半径），"
        "不是「余弦相似度图 + 连通分量」")
    return function(candidates, similarity)


def test_en3_connected_components_are_replayable_and_order_independent():
    """E-N3：连通分量**与输入顺序无关**，且链上的两端会进同一个事件。

    两次跑法：① 直接喂 `_similarity_components`，把输入打乱 5 次；② 走 CLI 的两个库
    （同一批数据、**插入顺序相反**）。两次的"逐组相同"都是图的属性，不是排序的巧合。
    """
    baseline = _labels(_groups_of(_graph_cluster(_chain_candidates(), 0.72)))
    assert baseline == [("answer/101", "answer/102", "answer/103"), ("answer/104",)], (
        f"链没有被并成一组（连通分量的承重处）：{baseline}")
    for seed in range(5):
        shuffled = _chain_candidates()
        random.Random(seed).shuffle(shuffled)
        assert _labels(_groups_of(_graph_cluster(shuffled, 0.72))) == baseline, (
            f"打乱输入顺序（seed={seed}）之后分组变了："
            f"{_labels(_groups_of(_graph_cluster(shuffled, 0.72)))}")


def test_en3_the_same_batch_in_another_storage_order_groups_the_same(env, tmp_path):
    """E-N3（②）：同一批数据、**相反的插入顺序** ⇒ 两个库的事件分组逐组相同。"""
    forward = _chain_library(tmp_path / "forward", (1, 2, 3, 4))
    backward = _chain_library(tmp_path / "backward", (4, 3, 2, 1))
    code_a, out_a, err_a = env.run("mm-events", forward, "--json")
    code_b, out_b, err_b = env.run("mm-events", backward, "--json")
    assert (code_a, code_b) == (0, 0), f"没跑通：{code_a} / {code_b}\n{err_a}{err_b}"
    assert _signature(_json_of(out_a)) == _signature(_json_of(out_b)), (
        "插入顺序不同 ⇒ 分组不同（连通分量不该依赖存储顺序）：\n"
        f"正序 {_signature(_json_of(out_a))}\n逆序 {_signature(_json_of(out_b))}")


def _chain_library(path: Path, order: tuple[int, ...]) -> Path:
    """把 `_chain_candidates` 那批数据按 `order` 写进一个新库（created_at 与内容都不变）。

    正文照 D-84 的规矩来：**多行** + 含 `--` + 一条**空值**——真实正文就是这样，单行夹具
    只能证明"简单输入下能跑"。
    """
    store = _new_store(path)
    texts = {
        1: "链上的第 1 条\n第二行：护住头颈，等主震过去再撤离。",
        2: "链上的第 2 条 -- 官方通报 -- 详见 https://example.com/--/notice",
        3: "链上的第 3 条\n\n这是第三行（中间还有空行）",
        4: "",
    }
    for src in order:
        candidate = next(item for item in _chain_candidates() if item.src_id == 100 + src)
        _entity(store, "answer", candidate.src_id, vector=candidate.vector,
                created_at=_epoch(2026, 3, 12, 9, 0, 0) + src, text=texts[src])
    store.close()
    return path


# ---------------------------------------------------------------- E-N3（分块 vs 逐对）

def _clustered_candidates(count: int, clusters: dict[int, list[int]]) -> list:
    """**簇状**候选：同一簇共用一维基向量，**每个孤立点独占一维**。

    `clusters` = `{基向量下标: [src_id, ...]}`，基向量取 `count` 维坐标轴
    （最大 ≈ 1,200 维，内存 11 MB，够小）。

    于是簇内余弦 = 1、簇间与孤点之间余弦 = 0，阈值取 0.99 时分组**完全确定**：
    每个簇一个组，其余每个点自成一组。

    ⚠️ 为什么不用随机向量：实测 8 维随机单位向量在阈值 0.6 下会把 1,200 条
    **全部并成一个连通分量**——那样"索引算错了"也还是"一个组"，判据空转。
    这条注释是那次空转的墓碑：**测试绿不等于有判据**。

    位置刻意跨 `_SIMILARITY_BLOCK`（512）的边界：511 与 512 分属相邻两块，
    1,100 在第三块，600 在第二块。
    """
    by_src = {src: axis for axis, members in clusters.items() for src in members}
    out = []
    for index in range(count):
        src = 5000 + index
        # 簇的轴放在**孤立点之后**（`count + axis`）：否则簇 0 与 index 0 的孤立点
        # 撞同一维，会把那个孤立点悄悄吞进簇里（实测就是这样少了两组）。
        axis = by_src.get(src)
        column_wanted = index if axis is None else count + axis
        vector = tuple(1.0 if column == column_wanted else 0.0
                       for column in range(count + len(clusters)))
        out.append(events_module._Candidate(kind="answer", src_id=src,
                                            created_at=float(index), vector=vector))
    return out


def test_en3b_the_blocked_dot_product_groups_the_same_as_pair_by_pair():
    """E-N3（性能改造）：**分块矩阵乘**与**逐对点积**必须给出**逐一相同**的分组。

    "40 秒变 0.4 秒"本身不是判据——一个恒返回 `[[全部]]` 的实现也能快。
    这条拿同一批候选、同一个阈值跑两版，比逐组签名：只有**边集**一致，分组才可能一致。

    数据是**簇状**的（见 `_clustered_candidates`），分组事先算得出来：
    两个簇 + 1,193 个孤立点 = 1,195 组。哪一簇并错、哪条边跨块漏掉，签名立刻不同。
    """
    # 块边界：511/512 相邻两块；600 在第二块；1100 在第三块
    clusters = {
        0: [5005, 5600, 6100],          # 跨三个块的一簇
        1: [5011, 5511, 5512, 5900],     # 跨块边界 511→512 的一簇
        # ② 这一簇**整簇都在第一块之后**（下标 612 与 812 都落在块 1，即 512..1023）：
        # 若实现漏算了后面的块，这一对永远不会被拿去比、簇并不起来、组数会多一组。
        # 前两个簇各自都有一个成员落在块 0，只靠它们**测不出**漏块（那是我第一版的漏洞：
        # 把 `for lo in range(0, min(count, BLOCK), BLOCK)` 改成只跑第一块，测试仍然是绿的）。
        2: [5612, 5812],                 # 下标 612 / 812，都在块 1
    }
    candidates = _clustered_candidates(1200, clusters)
    blocked = events_module._similarity_components(candidates, 0.99)
    pair_by_pair = events_module._similarity_components_pure(candidates, 0.99)

    assert _labels(_groups_of(blocked)) == _labels(_groups_of(pair_by_pair)), (
        "分块实现与逐对实现的分组不同——换实现把语义改了")
    # **钉住期望分组**：三个簇（3 / 4 / 2 条）+ 1,191 个孤立点 = 1,194 组
    assert len(blocked) == 1194, (
        f"分块实现给出 {len(blocked)} 组，期望 1194（三个簇 + 1,191 个孤立点）："
        f"跨块边、簇内边或块偏移算错了")
    sizes = sorted((len(group) for group in blocked.values()), reverse=True)
    assert sizes[:4] == [4, 3, 2, 1], f"最大的四组是 {sizes[:4]}，期望 [4, 3, 2, 1]"


def test_en3c_a_threshold_exactly_on_a_dot_product_still_connects():
    """阈值**恰好等于**点积时算连边（`>=` 不是 `>`），两版都得这样。

    这是两版最容易分叉的一处：float32 的 512 维点积在恰好相等时可能少一个 ulp，
    实现里因此用 float64 累加。dims=8 让它成为一条**确定**的边界用例。
    """
    basis = events_module._Candidate(kind="answer", src_id=1, created_at=0.0,
                                     vector=(1.0, 0.0, 0.0, 0.0))
    same = events_module._Candidate(kind="answer", src_id=2, created_at=1.0,
                                    vector=(1.0, 0.0, 0.0, 0.0))
    for function in (events_module._similarity_components,
                     events_module._similarity_components_pure):
        groups = function([basis, same], 1.0)
        assert len(groups) == 1, (
            f"{function.__name__}：余弦恰好 = 阈值（1.0）时没有连边——`>=` 写成了 `>`")


# ---------------------------------------------------------------- E-N4


def test_en4_the_old_threshold_flag_still_works_and_says_it_was_renamed(env, library):
    """E-N4：`--threshold` 保留成**隐藏别名**（老脚本别断）+ stderr 打**一行**改名提示。"""
    code_new, out_new, err_new = env.run("mm-events", library, "--similarity", "0.72", "--json")
    code_old, out_old, err_old = env.run("mm-events", library, "--threshold", "0.72", "--json")
    assert (code_new, code_old) == (0, 0), (
        f"`--threshold` 这条老路断了：新名 {code_new} / 旧名 {code_old}\n{err_new}{err_old}")
    assert err_new == "", f"用新名不该有提示：{err_new!r}"
    assert "已改名" in err_old and "语义也变了" in err_old, (
        f"旧名的改名提示没打出来（或没说清语义变了）：{err_old!r}")
    assert len([line for line in err_old.splitlines() if line.strip()]) == 1, (
        f"改名提示只该一行（脚本会把它当噪音）：{err_old!r}")
    assert _signature(_json_of(out_old)) == _signature(_json_of(out_new)), (
        "别名映射错了：同一个数（0.72）走两个名字给出了不同的划分")


# ---------------------------------------------------------------- E-N5


def test_en5_more_than_five_thousand_candidates_is_refused_before_the_graph(
        env, library, monkeypatch):
    """E-N5：候选 > 5000 ⇒ **3**，且**不建相似度图**（spy 证明它提前返回）。

    这条判据防的是"悄悄降级"：O(n²) 在 5 万条上要跑几小时，静默改成"只比前 5000 条"
    会给出一个看起来正常、实际错的划分。这里把 `_similarity_components` 换成**一被调用
    就炸**的 spy —— 所以"退 3"必须发生在它之前。
    """
    limit = getattr(events_module, "MAX_GRAPH_CANDIDATES", None)
    assert limit is not None, (
        "规模闸不在：mmcmd.events 没有 MAX_GRAPH_CANDIDATES —— O(n²) 的相似度图没有上限")
    over = limit + 1
    fake = events_module._Collected(
        candidates=[events_module._Candidate(kind="answer", src_id=index,
                                            created_at=float(index),
                                            vector=(1.0, 0.0, 0.0, 0.0))
                    for index in range(over)],
        counts={"answer": over},
        skipped={key: 0 for key, _label in events_module._SKIP_LABELS},
        rows_seen=over)
    calls: list[int] = []

    def spy(candidates, similarity):
        calls.append(len(candidates))
        raise AssertionError("规模闸没拦住：相似度图被建了（O(n²) 不许静默降级）")

    monkeypatch.setattr(events_module, "_similarity_components", spy)
    monkeypatch.setattr(events_module, "_collect", lambda store, kinds: fake)

    code, out, err = env.run("mm-events", library)
    assert calls == [], f"相似度图在退 3 之前就被建了（{calls} 条）"
    assert code == 3, f"候选 {over} 条不是退 3，而是 {code}：{out}{err}"
    for needle in ("O(n²)", "5000", "532 条", "5 万条", "v2", "ANN"):
        assert needle in err, f"规模闸的消息里没有 {needle!r}：{err}"


# ---------------------------------------------------------------- E-N6


def test_en6_zero_candidates_is_still_success_with_the_next_step(env, tmp_path):
    """E-N6：0 候选（有行、没有向量）⇒ 0，且教下一步（不退化、也不静默）。"""
    store = _new_store(tmp_path / "no-vector")
    store.put_row(EntityKey("article", 7001),
                  {"title": "这一条没有向量", "created_at": _epoch(2026, 3, 12, 9)})
    store.close()
    path = tmp_path / "no-vector"

    code, out, err = env.run("mm-events", path)
    assert (code, err) == (0, ""), f"0 候选不该非 0、也不该有 stderr：{code} / {err}"
    assert "事件数：0 个" in out, f"没打出「0 个事件」：\n{out}"
    assert "相似度阈值 0.72" in out, f"0 候选时没回显本次用的参数：\n{out}"
    assert "跳过 1 条：没有向量" in out, f"为什么没有候选没说清（静默丢）：\n{out}"
    assert "mm-import" in out or "mm-corpus-add" in out, f"没教下一步：\n{out}"

    # 空库那一半（E-7 也钉着）：0 候选不是错误，提示照旧
    empty = _new_store(tmp_path / "empty-graph")
    empty.close()
    code_empty, out_empty, err_empty = env.run("mm-events", tmp_path / "empty-graph")
    assert (code_empty, err_empty) == (0, ""), f"空库不该非 0：{code_empty} / {err_empty}"
    assert "事件数：0 个" in out_empty and "相似度阈值 0.72" in out_empty, out_empty
    assert "这个库里还没有可聚成事件的内容" in out_empty, out_empty
