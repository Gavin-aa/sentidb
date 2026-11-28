"""`mm-hybrid --follower` 认**人话**（`url_token`）也认主码，且两条给同一份候选。

## 这条判据的由来（实测，不是设想）

```
$ mm-hybrid --follower dml9186                          ⇐ 主页标识
关系侧候选：m = 0 条
$ mm-hybrid --follower 62d206d17493aa633a52d466fea4c776  ⇐ 同一个人的主码
关系侧候选：m = 12 条
```

`mm-query ... FOLLOWING` 与 `mm-graph --seed` 都**先解析 token**（`querylang._resolve_follower`
与 `cli._resolve_graph_user`），只有 `mm-hybrid --follower` 直接把它当主码用 —— 后果是
**静默 0 条**：用户会以为"这个人没写过"，而不是"这一格要的是另一串编号"。

## 判据为什么这样写

静默 0 条与"真的没有候选"在**读数上不可区分**，所以只断 `rc == 0` 或只断"命令跑起来了"
都是恒真。这里断的是**两个值给同一个 m**：只要有一边没解析，两边就会分叉。
再加一条"未知的人要明说（1）"——把"静默"这个失败方式本身也钉住。
"""

from __future__ import annotations

import re

import pytest

from sentidb import appdb
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

DIM = 8

#: 两个人：`HOME` **关注** `FOLLOWED`；两条回答都是 `FOLLOWED` 写的。
#: `--follower` 给的是**观察者**（用"他关注的人"那一侧），所以下面测 `HOME`。
HOME = f"{1:032x}"
FOLLOWED = f"{2:032x}"
HOME_TOKEN = "home-alice"
FOLLOWED_TOKEN = "followed-person"


@pytest.fixture
def env(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)

    def run(*argv: str):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    app_db = tmp_path / "appdata" / "app.db"
    principal = appdb.bootstrap_admin(app_db, "alice", "pw-alice")

    path = tmp_path / "store"
    model = HashingEmbedding(dim=DIM)
    store = loader.create_multimodel_store(path, embedding=model)
    for src_id in (1001, 1002):
        text = f"正文 {src_id}"
        store.put(EntityKey("answer", src_id),
                  row={"author_id": FOLLOWED, "question_id": 3001, "body_text": text,
                       "voteup_count": 500, "comment_count": 0, "created_at": src_id},
                  vector=[float(value) for value in model.embed([text])[0]])
    for user_id, token in ((HOME, HOME_TOKEN), (FOLLOWED, FOLLOWED_TOKEN)):
        store.put_row(EntityKey("user", user_id),
                      {"url_token": token, "name": token, "headline": "",
                       "follower_count": 0, "answer_count": 2})
    store.put_edge("follow", HOME, FOLLOWED)
    store.close()

    appdb.write_session(app_db, principal, store=path)

    def hybrid(follower: str):
        return run("mm-hybrid", "--store", str(path), "--app-db", str(app_db),
                   "--follower", follower, "--query", "正文",
                   "--min-voteup", "0", "--embedding", "hash",
                   "-k", "3", "--explain")

    return hybrid


def _relation_candidates(out: str) -> int:
    """从 `--explain` 那行里取关系侧的候选数 m。取不到就当场失败（不返回 0 兜底）。"""
    found = re.search(r"关系侧候选：m = (\d+) 条", out)
    assert found is not None, f"输出的计划里没有「关系侧候选：m = N 条」这一行：{out!r}"
    return int(found.group(1))


def test_the_url_token_and_the_primary_key_give_the_same_candidates(env):
    """**同一个观察者的主页标识与主码，关系侧候选数必须相同。**

    红的样子：去掉 handler 里那次解析 ⇒ 主页标识那一格 m=0、主码那一格 m=2（`HOME` 关注
    的 `FOLLOWED` 写过两条回答），两边分叉。**只断 `rc == 0` 抓不到它**（两边都是 0）。
    """
    code_token, out_token, err_token = env(HOME_TOKEN)
    assert code_token == 0, (out_token, err_token)
    code_key, out_key, err_key = env(HOME)
    assert code_key == 0, (out_key, err_key)

    by_token = _relation_candidates(out_token)
    by_key = _relation_candidates(out_key)
    assert by_token == by_key, (
        f"主页标识与主码给了不同的候选数：token={by_token} / key={by_key}"
        f"（夹具里这个人写过 2 条回答 ⇒ 两边都该是 2）")
    assert by_token == 2, (f"`HOME` 关注的 `FOLLOWED` 写过 2 条回答，候选数应当是 2，"
                           f"实际 {by_token}")


def test_an_unknown_follower_is_refused_by_name_instead_of_silently_matching_nothing(env):
    """**找不到的人要明说（1）**，不许静默 0 条。

    红的样子：把解析换成 `.get(..., 原值)` 之类的"宽进"写法 ⇒ 这一条拿到 rc=0
    （命令跑起来了、0 条），红在 `code == 1` 那一句。
    """
    code, out, err = env("no-such-person")
    assert code == 1, (code, out, err)
    assert "no-such-person" in err, err
    assert "Traceback" not in err, err
    # 静默 0 条那个失败方式的特征：跑起来了、还打了计划 ⇒ 这两样都不该出现
    assert "关系侧候选" not in out, out
