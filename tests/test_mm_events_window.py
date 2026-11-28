"""`mm-events --since/--until` 的判据：事件必须先能被限定在一段时间里。

## 为什么要有这一组（用户实测提出）

D-88 之后聚类能认出话题了，但**没有时间约束** ⇒ 一份跨十年的语料会把同一话题
十年前的帖子并成"一个事件"。真库实测：默认阈值下最大那组 22 条，跨度
**1176 天**（2023-03-17 ~ 2026-06-06）。那不是事件，是话题。

用户的判断很直接：「时间跨度问题，我们完全可以加参数限制时间范围」。
这一组钉的就是这件事 —— 与 `mm-timeline` **同一套语义**（Asia/Shanghai 自然日、
含首含尾），否则"同一段时间"在两条命令里会是两个区间，而用户会拿它们互相对数。

## 六条判据

* **W-1**：窗口真的参与聚类（不是只过滤输出）。造两条**相距很远**但向量相同的
  内容：无窗口 ⇒ 1 个事件 2 条；加窗口只含其中一条 ⇒ 1 个事件 1 条。
  红的样子：只把窗口用在打印上 ⇒ 第二个断言仍是 2。
* **W-2**：`窗口内 + 窗口外 == 候选`，且两个数都来自实测（不是写死的）。
* **W-3**：边界按**上海自然日**、含首含尾：`--since 2026-03-12 --until 2026-03-12`
  含 12 号 00:00:00 与 23:59:59（上海），不含 13 号 00:00:00。红的样子：按 UTC
  落端点 ⇒ 12 号 00:00 上海被排除（整体错 8 小时，且不会有别的判据红）。
* **W-4**：不给窗口 ⇒ 输出里**没有**「时间窗」与「窗口外」两行（别在没给参数时
  也打一句"窗口不限"——那会让"这次到底限制过没有"看不出来）。
* **W-5**：`--json` 里窗口是**两个数字端点**（`from`/`to`，epoch 秒）+ `in_window`
  / `outside_window`，脚本据此能证明"这次算的是哪一段"。
* **W-6**：倒置窗口 ⇒ **3**，且那句话说的是"你把两个日期填反了"（与 `mm-timeline`
  同一裁定：按天判，不按端点判 —— 按端点判就成了"空窗口"，用户会以为这段时间没数据）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader

DIM = 8
SHANGHAI = ZoneInfo("Asia/Shanghai")
NEAR = [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
OTHER = [0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]


def _stamp(year: int, month: int, day: int, hour: int = 12) -> int:
    """上海时区的某个时刻 → 秒级时间戳。"""
    return int(datetime(year, month, day, hour, tzinfo=SHANGHAI).timestamp())


def _store(path: Path) -> MultiModelStore:
    return loader.create_multimodel_store(path, embedding=HashingEmbedding(dim=DIM))


def _put(store: MultiModelStore, src_id: int, *, vector, created_at: int, text: str) -> None:
    store.put(EntityKey("article", src_id),
              row={"title": text, "excerpt": text, "created_at": created_at},
              vector=[float(value) for value in vector])


@pytest.fixture
def cli(capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)

    def run(*argv: str) -> tuple[int, str, str]:
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


@pytest.fixture
def run_on(tmp_path, cli):
    """建库 + 一个 app.db，返回 `(跑命令的函数, 库路径)`。"""
    store_path = tmp_path / "mm"
    store = _store(store_path)
    # 两条向量**相同**、时间**相隔两年**：无窗口时必然并成一个事件。
    _put(store, 1, vector=NEAR, created_at=_stamp(2024, 3, 12), text="同一话题的早期讨论")
    _put(store, 2, vector=NEAR, created_at=_stamp(2026, 3, 12), text="同一话题的近期讨论")
    _put(store, 3, vector=OTHER, created_at=_stamp(2026, 3, 12), text="另一个话题")
    store.close()

    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    for other in appdb.session_principals(app_db):
        if other != admin:
            appdb.delete_session(app_db, other)
    appdb.write_session(app_db, admin, store=store_path)

    def run(*extra: str) -> tuple[int, str, str]:
        return cli("mm-events", "--store", str(store_path),
                   "--app-db", str(app_db), *extra)

    return run, store_path


def test_the_window_actually_takes_part_in_clustering(run_on) -> None:
    """**W-1**：窗口必须改变**聚类输入**，不能只过滤打印。

    两条向量相同、时间相隔两年。无窗口 ⇒ 最小那个事件 2 条；窗口只含 2026 ⇒ 1 条。
    """
    run, _store_path = run_on

    code, out, _err = run("--json")
    assert code == 0, (code, out)
    payload = json.loads(out)
    no_window = sorted((event["size"] for event in payload["events"]), reverse=True)
    assert no_window[0] == 2, no_window

    code, out, _err = run("--json", "--since", "2026-03-01", "--until", "2026-03-31")
    assert code == 0, (code, out)
    payload = json.loads(out)
    sizes = [event["size"] for event in payload["events"]]
    assert max(sizes) == 1, (
        f"窗口里每个话题只剩 1 条，最大事件应为 1 条，实际 {sizes}："
        f"这说明窗口只用在了输出上，没有参与聚类")


def test_in_window_plus_outside_equals_candidates(run_on) -> None:
    """**W-2**：两个数来自实测，且加起来等于候选。"""
    run, _store_path = run_on
    code, out, _err = run("--since", "2026-03-01", "--until", "2026-03-31")
    assert code == 0, (code, out)
    line_window = [line for line in out.splitlines() if line.startswith("窗口内 ")]
    assert line_window, out
    numbers = [int(chunk) for chunk in __import__("re").findall(r"\d+", line_window[0])]
    inside, outside = numbers[0], numbers[1]
    candidates = int(__import__("re").search(r"候选：(\d+) 条", out).group(1))
    assert inside + outside == candidates, (inside, outside, candidates)
    assert outside == 1, (outside, "只有 2024 那条在窗口外")


def test_the_window_is_a_shanghai_calendar_day_inclusive(run_on) -> None:
    """**W-3**：按上海自然日、含首含尾。红的样子：按 UTC 落端点 ⇒ 12 号零点被排除。"""
    run, _store_path = run_on
    code, out, _err = run("--json", "--since", "2026-03-12", "--until", "2026-03-12")
    assert code == 0, (code, out)
    payload = json.loads(out)
    assert payload["window"]["until_inclusive"] is True
    assert payload["window"]["from"] == _stamp(2026, 3, 12, hour=0)
    assert payload["window"]["to"] == _stamp(2026, 3, 13, hour=0)
    # 12 号**中午**那条必须在窗口里（按 UTC 落端点会把它算到 11 号 16:00 之前）
    members = [member for event in payload["events"] for member in event["members"]]
    assert {member["src_id"] for member in members} == {2, 3}, members


def test_no_window_prints_no_window_lines(run_on) -> None:
    """**W-4**：不给窗口 ⇒ 不许出现「时间窗」「窗口外」两类行。"""
    run, _store_path = run_on
    code, out, _err = run()
    assert code == 0, (code, out)
    assert "时间窗：" not in out, out
    assert "窗口外" not in out, out


def test_json_carries_the_window_as_numbers(run_on) -> None:
    """**W-5**：`--json` 的窗口是两个数字端点 + 两个计数。"""
    run, _store_path = run_on
    code, out, _err = run("--json", "--since", "2026-03-01", "--until", "2026-03-31")
    assert code == 0, (code, out)
    payload = json.loads(out)
    # 端点是 epoch **秒**（浮点形态与 `mm-timeline` 一致；两个命令必须能互相对数）
    for key in ("from", "to"):
        value = payload["window"][key]
        assert isinstance(value, (int, float)) and not isinstance(value, bool), value
        assert float(value).is_integer(), value
    assert payload["in_window"] + payload["outside_window"] == payload["candidate_count"]
    assert payload["in_window"] == 2


def test_an_inverted_window_says_you_filled_it_backwards(run_on) -> None:
    """**W-6**：倒置 ⇒ 3，且说的是"填反了"而不是"空窗口"。"""
    run, _store_path = run_on
    code, out, err = run("--since", "2026-03-13", "--until", "2026-03-12")
    assert code == 3, (code, out, err)
    assert "晚于" in err, err
    assert "反向" in err or "填反" in err or "没有任何一天" in err, err
