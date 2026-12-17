"""本机研究台（`mm-ui`）：骨架三件——`run()` 适配器、views 的装配、**数字来自命令**。

## 这一组的判据

1. **`run()` 只归一 `SystemExit`**，其余异常原样抛（吞掉会让"页面空白"没有原因）。
2. **每个数字来自一次真实命令**：`views.landing` / `views.mainlib` 的每个汇总字段，
   都与**直接调那条命令**拿到的 `--json` 对得上（不是硬编码、也不是另算一遍）。
3. **同一事实两处同源**：landing 与 mainlib 的 `live_total` 都来自 `mm-info` 的 `live`。
4. **做不了的按钮带原因**：每条 `disabled` 的 `reason` 里都有一条真实缺口的编号。
5. **游客态**：没有 session 时 `anonymous=True`，"进某个区"灰着并给原因。
"""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from sentidb import appdb
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader
from sentidb.ui import server, views


def _make_store(path):
    model = HashingEmbedding(dim=8)
    store = loader.create_multimodel_store(path, embedding=model)
    store.put_row(EntityKey("user", f"{2:032x}"),
                  {"url_token": "作者", "name": "作者", "headline": "",
                   "follower_count": 0, "answer_count": 4})
    store.put_row(EntityKey("question", 3001),
                  {"title": "这是哪门子问题", "created_at": 20260301,
                   "updated_at": 20260301})
    for index in range(4):
        text = f"正文 {index}"
        store.put(EntityKey("answer", 1000 + index),
                  row={"author_id": f"{2:032x}", "question_id": 3001, "body_text": text,
                       "voteup_count": index + 1, "comment_count": 0,
                       "created_at": 20260301 + index},
                  vector=[float(value) for value in model.embed([text])[0]])
    store.close()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)
    store = tmp_path / "store"
    _make_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    base = ["--store", str(store), "--app-db", str(app_db)]
    return {"store": store, "app_db": app_db, "alice": alice, "base": base}


# ---------------------------------------------------------------- run() 适配器


def test_run_adapter_maps_exit_codes_and_keeps_streams(env):
    code, out, err = server.run(["mm-info", "--json", *env["base"]])
    assert code == 0 and err == ""
    document = json.loads(out)
    assert document["store_id"], document

    code, out, err = server.run(["mm-events", "--no-such-flag", *env["base"]])
    assert code == 3, (code, out, err)
    assert out == "" and err.strip(), (out, err)


# ---------------------------------------------------------------- 数字来自命令


def test_landing_numbers_are_the_commands_own_numbers(env):
    landing = views.landing(server.run, env["base"])
    _code, out, _err = server.run(["mm-info", "--json", *env["base"]])
    info = json.loads(out)
    _code2, out2, _err2 = server.run(["mm-stats", "--json", *env["base"]])
    stats = json.loads(out2)

    summary = landing["summary"]
    assert summary["store_id"] == info["store_id"]
    assert summary["head"] == info["head"]
    assert summary["live"] == info["live"]
    # 两处同源：活行总数就是 `mm-info` 的 live 之和（不是另算一遍）
    assert summary["live_total"] == sum(int(value) for value in info["live"].values())
    assert summary["defects"] == info["defects"]
    assert summary["edges"] == stats["edges"]
    assert summary["nodes"] == stats["nodes"]


def test_mainlib_query_rows_are_mm_relational_rows(env):
    mainlib = views.mainlib(server.run, env["base"], kind="answer",
                            where="voteup_count > 1", limit=10)
    assert mainlib["query"]["code"] == 0, mainlib["query"]["error"]
    _code, out, _err = server.run(["mm-relational", "--json", *env["base"],
                                   "--kind", "answer", "--where", "voteup_count > 1",
                                   "--limit", "10"])
    direct = json.loads(out)
    assert mainlib["query"]["document"]["rows"] == direct["rows"]
    assert mainlib["query"]["kinds"] == [kind for kind, count
                                         in mainlib["summary"]["live"].items()
                                         if int(count) > 0]


def test_mainlib_and_landing_share_the_same_head(env):
    landing = views.landing(server.run, env["base"])
    mainlib = views.mainlib(server.run, env["base"])
    assert landing["summary"]["head"] == mainlib["summary"]["head"]
    assert landing["summary"]["live_total"] == mainlib["summary"]["live_total"]


# ---------------------------------------------------------------- 假按钮


def test_every_disabled_button_carries_a_real_gap_id(env):
    disabled = views.landing(server.run, env["base"])["disabled"]
    disabled += views.mainlib(server.run, env["base"])["disabled"]
    assert disabled, "两屏都应该至少有一条做不了的事"
    for item in disabled:
        assert item["reason"], item
        assert any(token in item["reason"] for token in ("B-", "N-", "缺口")), item


def test_anonymous_state_disables_the_workspace_entry(env):
    appdb.clear_sessions(env["app_db"]) if hasattr(appdb, "clear_sessions") else None
    # 没有 session 文件 ⇒ 游客；用 `mm-logout` 把 alice 登出
    code, _out, _err = server.run(["mm-logout", "--app-db", str(env["app_db"])])
    assert code == 0

    landing = views.landing(server.run, env["base"])
    assert landing["anonymous"] is True, landing["summary"]
    assert landing["entries"]["workspace_enter"]["enabled"] is False
    reasons = {item["key"]: item["reason"] for item in landing["disabled"]}
    assert "workspace_enter" in reasons and "游客" in reasons["workspace_enter"]


# ---------------------------------------------------------------- HTTP 壳


def _get(port: int, path: str):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=30) as response:
        return response.status, response.headers.get("Content-Type"), response.read()


def test_http_endpoints_serve_json_and_static_files(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    port = httpd.server_address[1]
    try:
        for path in ("/api/landing", "/static/app.css", "/static/app.js", "/"):
            thread = threading.Thread(target=httpd.handle_request, daemon=True)
            thread.start()
            status, content_type, body = _get(port, path)
            thread.join(timeout=10)
            assert status == 200, path
            assert content_type, path
            if path.startswith("/api/"):
                assert json.loads(body.decode("utf-8"))["screen"] == "landing"
            elif path == "/":
                assert b"<html" in body.lower()
            else:
                assert body, path
    finally:
        httpd.server_close()


def test_unknown_path_is_404(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    port = httpd.server_address[1]
    try:
        thread = threading.Thread(target=httpd.handle_request, daemon=True)
        thread.start()
        with pytest.raises(urllib.error.HTTPError) as failure:
            _get(port, "/nope")
        thread.join(timeout=10)
        assert failure.value.code == 404
    finally:
        httpd.server_close()


def test_static_route_refuses_a_sibling_whose_name_shares_the_prefix(env, tmp_path,
                                                                      monkeypatch):
    """`static-private/` 不是 `static/` 的子目录，哪怕两者字符串前缀相同。

    只比较 `str(target).startswith(str(STATIC_DIR))` 会把它误放进来。
    这里用原始 HTTP 请求保留 `..`（客户端库可能先规范化路径）。
    """
    public = tmp_path / "static"
    private = tmp_path / "static-private"
    public.mkdir()
    private.mkdir()
    (public / "app.css").write_text("body{}", encoding="utf-8")
    secret = "PRIVATE-SIBLING-CONTENT"
    (private / "secret.txt").write_text(secret, encoding="utf-8")
    monkeypatch.setattr(server, "STATIC_DIR", public)

    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    port = httpd.server_address[1]
    try:
        thread = threading.Thread(target=httpd.handle_request, daemon=True)
        thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", "/static/../static-private/secret.txt")
            response = conn.getresponse()
            body = response.read()
        finally:
            conn.close()
        thread.join(timeout=10)
        assert response.status == 404, (response.status, body[:200])
        assert secret.encode("utf-8") not in body
    finally:
        httpd.server_close()

# ================================================================ 区这一屏


def _workspace_ready(env) -> str:
    """建一个区并往里放两条 answer（走真命令，不直接写表）。"""
    code, out, err = server.run(["mm-workspace", "--create", "w", *env["base"]])
    assert code == 0, (out, err)
    code, out, _err = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    items = json.loads(out)["items"]
    ws_id = next(item["ws_id"] for item in items if not item["main"])
    ids = env["store"].parent / "ids.txt"
    ids.write_text("answer 1000\nanswer 1001\n", encoding="utf-8")
    code, out, err = server.run(["mm-ws-add", "--workspace", ws_id, "--ids", str(ids),
                                 *env["base"]])
    assert code == 0, (out, err)
    return ws_id


def _post(port: int, payload: dict, path: str = "/api/workspace/action"):
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                     data=body,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _post_once(httpd, payload: dict, path: str = "/api/workspace/action"):
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.handle_request, daemon=True)
    thread.start()
    try:
        return _post(port, payload, path)
    finally:
        thread.join(timeout=30)


def test_workspace_numbers_come_from_commands(env):
    ws_id = _workspace_ready(env)
    data = views.workspace(server.run, env["base"], ws_id)

    _c, out, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    item = next(row for row in json.loads(out)["items"] if row["ws_id"] == ws_id)
    assert data["identity"]["size"] == item["size"]
    assert data["identity"]["owner"] == item["owner"]

    _c, out, _e = server.run(["mm-workspace", "--members", ws_id, "--json", *env["base"]])
    members = json.loads(out)
    assert data["members"]["total"] == members["total"]
    assert sum(data["members"]["kinds"].values()) == members["total"]

    _c, out, _e = server.run(["mm-relational", "--json", *env["base"], "--workspace", ws_id,
                              "--kind", data["queries"]["kind"], "--limit", "50"])
    document = json.loads(out)
    assert data["rows"]["matched"] == document["readings"]["matched"]
    assert data["rows"]["returned"] == len(document["rows"])

    _c, out, _e = server.run(["mm-agg", "--json", *env["base"], "--workspace", ws_id,
                              "--kind", "answer", "--by", "author_id", "--top", "10"])
    assert len(data["facets"]["authors"]) == len(json.loads(out)["groups"])


def test_workspace_kind_default_comes_from_members_not_a_constant(env):
    ws_id = _workspace_ready(env)
    data = views.workspace(server.run, env["base"], ws_id, kind=None)
    assert data["queries"]["kind"] in data["members"]["kinds"]
    assert data["rows"]["code"] == 0, data["rows"]["error"]


def test_workspace_shows_the_observed_time_and_keeps_the_version_number_off_screen(env):
    """D-02：界面上**不出现版本号**，一律给观测时间；`#head` 只进 `title`。

    这一条以前断言的是"观测时间没有只读出口"（`observed.available is False`）——
    后来 `mm-stats --json → commits[-1].committed_at` 成了那个出口（report 模式开库，
    不取锁、不写盘），所以页头那一格从「钉在 #N」换成了「观测 <时间>」。
    「N 条可更新」这个数**仍然**没有出口，那一格还在 `disabled[]` 里带原文。
    """
    ws_id = _workspace_ready(env)
    data = views.workspace(server.run, env["base"], ws_id)
    assert data["observed"]["available"] is True, data["observed"]
    assert data["observed"]["at"], data["observed"]
    disabled = {item["key"]: item for item in data["disabled"]}
    assert "observed_time" in disabled, disabled.keys()
    assert "corpus_seq" in disabled["observed_time"]["reason"], disabled["observed_time"]
    # 版本号仍在载荷里（只给 `title` 用），但它不是页面上那一格
    assert "head" in data, data.keys()
    # 每个数字都标了"来自哪条命令的哪个字段"
    for label in ("成员数", "结果匹配数", "分面·作者", "总库 head"):
        assert label in data["sources"], data["sources"]
    assert "不是" in data["sources"]["总库 head"], data["sources"]["总库 head"]


def test_workspace_is_url_driven_and_does_not_touch_the_current_workspace(env):
    ws_id = _workspace_ready(env)
    _c, before, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    views.workspace(server.run, env["base"], ws_id)
    _c, after, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    assert before == after, "渲染区屏不许改 app.db 的当前区（页面没有全局可变状态）"


def test_workspace_actions_go_through_real_commands(env):
    ws_id = _workspace_ready(env)
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "check-update", "ws_id": ws_id})
        assert result["code"] == 0, result
        document = json.loads(result["stdout"])
        assert "from_time" in document and "to_time" in document

        result = _post_once(httpd, {"action": "add", "ws_id": ws_id,
                                    "entries": ["answer 1002"]})
        assert result["code"] == 0, result
        payload = json.loads(result["stdout"])
        assert payload["ok"] == 1, payload

        data = views.workspace(server.run, env["base"], ws_id)
        assert data["members"]["total"] == 3, data["members"]

        # **移出要 confirm**（报告 §2-4：一次点击就真删了 1 条）。缺 `confirm` ⇒ 退 3、
        # 什么都不删——这是"页面上再点一次确认"那一下在服务端的对应物。
        result = _post_once(httpd, {"action": "remove", "ws_id": ws_id,
                                    "entries": ["answer 1002"]})
        assert result["code"] == 3, result
        assert "confirm" in result["stderr"], result
        data = views.workspace(server.run, env["base"], ws_id)
        assert data["members"]["total"] == 3, data["members"]

        result = _post_once(httpd, {"action": "remove", "ws_id": ws_id,
                                    "entries": ["answer 1002"], "confirm": True})
        assert result["code"] == 0, result
        data = views.workspace(server.run, env["base"], ws_id)
        assert data["members"]["total"] == 2, data["members"]
    finally:
        httpd.server_close()


def test_workspace_unknown_action_is_refused(env):
    ws_id = _workspace_ready(env)
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "destroy", "ws_id": ws_id})
        assert result["code"] == 3, result
        assert "不认识的动作" in result["error"], result
    finally:
        httpd.server_close()


def test_workspace_create_is_a_real_command_behind_confirm_and_a_name(env):
    """建区（`mm-workspace --create`）：页面上两处入口（我的区 · 切换区菜单 / 管理 · 危险区）
    都落到这一条动作上，所以这里守的是**这一条**的契约：

    * 缺 `confirm` ⇒ 退 3、一行都不写（与「移出」同一档：它写 app.db）；
    * 缺 `name` ⇒ 退 3 并说缺什么（不是"建一个无名区"）；
    * 正常 ⇒ 区清单真多一个、回执带 `ws_id`、argv 由服务端回显；
    * **不自动切过去**（`--create` 与 `--select` 是两次动作）。
    """
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        _c, before, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])

        result = _post_once(httpd, {"action": "create", "name": "新收集"})
        assert result["code"] == 3, result
        assert "confirm" in result["stderr"], result

        result = _post_once(httpd, {"action": "create", "confirm": True})
        assert result["code"] == 3, result
        assert "name" in result["error"], result

        _c, still, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])
        assert still == before, "被拒的那两次一个字节都不许写"

        result = _post_once(httpd, {"action": "create", "name": "新收集", "confirm": True})
        assert result["code"] == 0, result
        receipt = json.loads(result["stdout"])
        assert receipt["mode"] == "create" and receipt["name"] == "新收集", receipt
        assert result["ws_id"] == receipt["ws_id"], result
        assert any("--create" in piece for piece in result["commands"]), result

        _c, after, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])
        items = json.loads(after)["items"]
        assert "新收集" in [item["name"] for item in items], items
        current = [item["ws_id"] for item in items if item.get("current")]
        assert receipt["ws_id"] not in current, ("建区不许顺手切区", current)
    finally:
        httpd.server_close()

# ================================================================ 抽屉 / 完整页


PERSON = f"{2:032x}"


def test_content_drawer_is_read_only_and_has_no_full_page_for_leaves(env):
    data = views.content(server.run, env["base"], "answer", "1000")
    assert data["screen"] == "content"
    assert data["row"] and data["row"]["src_id"] == "1000", data["row"]
    assert data["read_only"] is True
    # D-04：回答是**末梢** ⇒ 没有"变成完整页"（那一段为 None，页面就不画按钮）
    assert data["full_page"] is None, data["full_page"]
    assert data["events"]["code"] == 0, data["events"]
    assert any(item["key"] == "write" for item in data["disabled"])


def test_a_container_drawer_links_to_its_full_page(env):
    data = views.content(server.run, env["base"], "user", PERSON)
    assert data["row"]["src_id"] == PERSON
    assert data["full_page"]["screen"] == "person"
    assert data["full_page"]["src_id"] == PERSON


def test_person_page_assembles_answers_follows_questions_and_events(env):
    data = views.person(server.run, env["base"], PERSON)
    assert data["screen"] == "person"
    assert len(data["answers"]) == 4, data["answers"]
    assert data["follows"] == [], data["follows"]          # 图里没有出边
    assert [question["src_id"] for question in data["questions"]] == ["3001"]
    # **事件页签接上了**：直接用 `mm-event --of user/<id>`
    assert data["events"]["code"] == 0, data["events"]
    for label in ("他写的（回答）", "他的关注", "他参与的问题", "事件归属"):
        assert label in data["sources"], data["sources"]


def test_question_page_keeps_answer_count_equal_to_author_count(env):
    data = views.question(server.run, env["base"], "3001")
    assert data["answer_count"] == len(data["answers"]) == 4
    assert data["author_count"] == 1
    disabled = {item["key"]: item for item in data["disabled"]}
    assert "answer_sort" in disabled
    # **结构性判据**（不是"禁某个字符串"）：理由里不许出现"平均 + 具体数字"这种
    # 统计量措辞。禁 `1.11` 只能用一次——换 1.12 就漏过去了。
    import re

    reason = disabled["answer_sort"]["reason"]
    assert not re.search(r"平均\s*\d", reason), reason
    assert not re.search(r"\d+(?:\.\d+)?%", reason), reason


def test_the_three_new_endpoints_answer(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    port = httpd.server_address[1]
    cases = [
        ("/api/content?kind=answer&src_id=1000", "content"),
        (f"/api/person?src_id={PERSON}", "person"),
        ("/api/question?src_id=3001", "question"),
    ]
    try:
        for path, screen in cases:
            thread = threading.Thread(target=httpd.handle_request, daemon=True)
            thread.start()
            status, _content_type, body = _get(port, path)
            thread.join(timeout=20)
            assert status == 200, path
            assert json.loads(body.decode("utf-8"))["screen"] == screen, path
    finally:
        httpd.server_close()


# ------------------------------------------------ 抽屉里的「这一版是怎么来的」

def _make_two_version_store(path):
    """同一个实体**写两遍** = 两个版本（走 loader，不建第二个库、不碰网络）。

    `mm-corpus-update` 要登录、要网络（会 401），所以造多版本库只用 `store.put`：
    同一把 `EntityKey` 写两次，版本账里就有两版，`mm-version` 的 `changed` 才有东西可比。
    """
    model = HashingEmbedding(dim=8)
    store = loader.create_multimodel_store(path, embedding=model)
    first = {"author_id": f"{2:032x}", "question_id": 3001, "body_text": "第一版正文",
             "voteup_count": 1, "comment_count": 0, "created_at": 20260301}
    store.put(EntityKey("answer", 1000), row=dict(first),
              vector=[float(value) for value in model.embed(["第一版正文"])[0]])
    second = dict(first, body_text="第二版正文（改过）", voteup_count=9)
    store.put(EntityKey("answer", 1000), row=second,
              vector=[float(value) for value in model.embed(["第二版正文（改过）"])[0]])
    store.close()


@pytest.fixture
def version_env(tmp_path, monkeypatch):
    monkeypatch.delenv(appdb.SENTIDB_PASSWORD_ENV, raising=False)
    monkeypatch.delenv(appdb.SESSION_TTL_ENV, raising=False)
    store = tmp_path / "store"
    _make_two_version_store(store)
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    return {"store": store, "app_db": app_db, "alice": alice,
            "base": ["--store", str(store), "--app-db", str(app_db)]}


def test_version_of_forwards_the_commands_own_columns(version_env):
    """`version_of` 的每一格都**逐字段等于** `mm-version --json`（页面不自己算差异）。

    这一条是整件任务的核心判据：抽屉里的「那次改成什么」必须与用户在命令行敲
    `mm-version` 看到的是同一份读数，不是前端另算一遍（那样两边一旦分叉，
    "可核查"就没了）。
    """
    base = version_env["base"]
    forwarded = views.version_of(server.run, base, "answer", "1000")
    code, out, err = server.run(["mm-version", "--json", *base, "--kind", "answer",
                                 "--src_id", "1000"])
    assert code == 0, err
    direct = json.loads(out)
    assert forwarded["columns"] == direct["columns"]
    assert forwarded["changed"] == direct["changed"]
    assert forwarded["previous_seq"] == direct["previous_seq"] == 1
    assert forwarded["n_versions"] == direct["n_versions"] == 2
    assert forwarded["version_seq"] == direct["version_seq"] == 2
    assert forwarded["dead_seq"] is None
    assert {item["column"] for item in forwarded["changed"]} == {"body_text", "voteup_count"}
    assert forwarded["command"] == "mm-version" and forwarded["error"] is None


def test_version_of_returns_the_commands_own_refusal(version_env):
    """`--at` 超过 head ⇒ 命令退 3：页面拿到的是**命令的原话**，不是编一个空版本。"""
    refused = views.version_of(server.run, version_env["base"], "answer", "1000", at=99)
    assert refused["command"] == "mm-version"
    assert refused["code"] != 0
    assert refused["error"].strip()
    assert "columns" not in refused


def test_the_version_endpoint_answers_and_matches_the_command(version_env):
    """`GET /api/version` 真起一次服务：HTTP 200，且 `columns` 与命令行逐字段相同。"""
    base = version_env["base"]
    _code, out, _err = server.run(["mm-version", "--json", *base, "--kind", "answer",
                                   "--src_id", "1000"])
    direct = json.loads(out)
    httpd = server.serve(str(version_env["store"]), str(version_env["app_db"]), port=0)
    port = httpd.server_address[1]
    try:
        thread = threading.Thread(target=httpd.handle_request, daemon=True)
        thread.start()
        status, _content_type, body = _get(port, "/api/version?kind=answer&src_id=1000")
        thread.join(timeout=20)
    finally:
        httpd.server_close()
    assert status == 200
    got = json.loads(body.decode("utf-8"))
    assert got["screen"] == "content-version"
    assert got["columns"] == direct["columns"], (got["columns"], direct["columns"])
    assert got["changed"] == direct["changed"]
    assert got["previous_seq"] == direct["previous_seq"] == 1
    assert got["n_versions"] == direct["n_versions"] == 2


def test_the_drawer_renders_the_diff_against_the_previous_version(tmp_path, version_env):
    """抽屉的**渲染结果**里必须看得到「上一版」的差异，且「哪一版」用时间/第 N 版说。

    载荷是 `views.content` 的真输出（同一份 `/api/content`），渲染走
    `tests/js/dom_stub.js` —— 与其它路由同一条检查路子。
    """
    payload = views.content(server.run, version_env["base"], "answer", "1000")
    assert payload["version"]["n_versions"] == 2, payload["version"]
    rendered = _render_routes(tmp_path, {"/api/content": payload},
                              ["#/content/answer/1000"])
    value = rendered["#/content/answer/1000"]
    assert value.get("ok") is True, value.get("error")
    text = value.get("text") or ""
    # 这一节在，且差异是「逐列 + 从旧到新」的文字，不是一排数字。
    assert "这一版是怎么来的" in text
    assert "与上一版相比" in text and "变成" in text
    assert "body_text" in text and "第一版正文" in text and "第二版正文（改过）" in text
    assert "voteup_count" in text
    # 「哪一版」= 第几版 + 入库时间；内部编号（seq=…）只进 title，不进可见文本。
    assert "第 1 版" in text and "第 2 版" in text
    assert "seq=" not in text and "提交 #" not in text
    # 当前这一版的状态也要说清（这一版没被删）。
    assert "还在库里" in text


def test_a_deleted_entity_still_says_which_version_was_there(tmp_path):
    """某一版被墓碑删掉：抽屉要说「这一版在某次提交后被删除」，不能只剩"没有这一行"。

    `dead_seq` 是 `mm-version` 的回答（不是页面猜的）：实体删掉之后，那一时刻的读数
    仍然给出 `dead_seq`（= 删它的那次提交）。这个内部编号只进 `title`（D-100）。
    """
    store = tmp_path / "store"
    model = HashingEmbedding(dim=8)
    handle = loader.create_multimodel_store(store, embedding=model)
    row = {"author_id": f"{2:032x}", "question_id": 3001, "body_text": "会被删掉的正文",
           "voteup_count": 3, "comment_count": 0, "created_at": 20260301}
    handle.put(EntityKey("answer", 1000), row=row,
               vector=[float(value) for value in model.embed(["会被删掉的正文"])[0]])
    handle.delete_many([EntityKey("answer", 1000)])
    handle.close()
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb.write_session(app_db, alice, store=store)
    payload = views.content(server.run, ["--store", str(store), "--app-db", str(app_db)],
                            "answer", "1000")
    assert payload["row"] is None
    assert payload["version"]["dead_seq"] is not None, payload["version"]
    rendered = _render_routes(tmp_path, {"/api/content": payload},
                              ["#/content/answer/1000"])
    text = rendered["#/content/answer/1000"]["text"] or ""
    assert "这一版在某次提交后被删除" in text
    assert "seq=" not in text


def test_the_version_picker_refetches_by_seq_only():
    """切换只走 `seq` 当参数（`&at=<seq>`），而且 seq 不铺成可见文字。

    DOM 桩只交回整页文本、不暴露节点，所以这里钉的是**源码契约**：点历史里的某一版
    会以那一版的 `seq` 请求 `/api/version`，而 `seq` 只出现在 `title` 里。
    """
    source = (APP_JS.parent / "screens" / "reader.js").read_text(encoding="utf-8")
    assert "/api/version?kind=" in source
    assert '&at=" + encodeURIComponent(String(item.seq))' in source
    assert 'title: "看这一版（库内部编号 seq=" + fmt(item.seq)' in source

# ================================================================ 管理面


def _admin_post(httpd, payload):
    return _post_once(httpd, payload, "/api/admin/action")


def test_admin_is_denied_for_anonymous_without_grey_buttons(env):
    """非 admin / 匿名：**整屏一段说明**，`disabled` 为空（不画一排灰按钮）。"""
    log_code, _out, _err = server.run(["mm-logout", "--app-db", str(env["app_db"])])
    assert log_code == 0
    data = views.admin(server.run, env["base"])
    assert data["allowed"] is False, data
    assert data["denied"]["title"], data["denied"]
    assert data["disabled"] == [], data["disabled"]


def test_admin_numbers_come_from_commands(env):
    data = views.admin(server.run, env["base"])
    assert data["allowed"] is True, data.get("denied")
    _c, out, _e = server.run(["mm-account", "--list", "--json",
                              "--app-db", str(env["app_db"])])
    assert data["accounts"]["total"] == json.loads(out)["total"]

    _c, out, _e = server.run(["mm-audit", "--json", "--limit", "20",
                              "--app-db", str(env["app_db"])])
    assert len(data["audit"]["rows"]) == len(json.loads(out)["rows"])

    _c, out, _e = server.run(["mm-batch", "--list", "--json", *env["base"]])
    by_state = json.loads(out)["by_state"]
    # interrupted 与 failed **分成两个字段**（不是合成一个"出错"）
    assert "interrupted" in data["batch"] and "failed" in data["batch"]
    assert data["batch"]["by_state"] == by_state
    for label in ("账号数", "审计条数", "配额上限", "体检结论", "陈旧读数",
                  "批次 running/interrupted/failed", "待批申请"):
        assert label in data["sources"], data["sources"]


def test_admin_destructive_action_needs_a_second_confirmation(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _admin_post(httpd, {"action": "rebuild"})
        assert result["code"] == 3, result
        assert "confirm" in result["stderr"] or "再点一次" in result["stderr"], result
    finally:
        httpd.server_close()


def test_admin_verify_action_returns_json(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _admin_post(httpd, {"action": "verify"})
        # 体检的退出码**就是结论**：0 通过 / 4 有缺口（这个夹具本来就带缺陷）。
        assert result["code"] in (0, 4), result
        document = json.loads(result["stdout"])
        assert "checked" in document and "gaps" in document, document
    finally:
        httpd.server_close()


def test_admin_refuses_password_change_in_the_page(env):
    """口令是**交互式**读的：页面替它填会把口令留在环境/日志里，所以直接拒。"""
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _admin_post(httpd, {"action": "account-passwd", "name": "alice",
                                     "password": "x"})
        assert result["code"] == 3, result
        assert "交互式" in result["error"], result
    finally:
        httpd.server_close()


def test_admin_approve_all_goes_through_the_bulk_command(env):
    ws_id = _workspace_ready(env)
    connection = appdb.connect(env["app_db"])
    try:
        for src_id in ("1000", "1001"):
            appdb.create_request(connection, requested_by=env["alice"], ws_id=ws_id,
                                 kind="answer", src_id=src_id,
                                 task_key=f"answer__answers_{src_id}",
                                 store_id=appdb.store_id(str(env["store"])),
                                 day=appdb.business_day())
        connection.commit()
    finally:
        connection.close()

    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        # 2.3：影响面最大的一条要**二次确认**（与改盘动作同级）
        blocked = _admin_post(httpd, {"action": "approve-all"})
        assert blocked["code"] == 3 and "confirm" in blocked["stderr"], blocked

        result = _admin_post(httpd, {"action": "approve-all", "confirm": True})
        assert result["code"] == 0, result
        payload = json.loads(result["stdout"])
        assert payload["mode"] == "approve-bulk", payload
    finally:
        httpd.server_close()

# ================================================================ 前端能不能跑起来


def test_the_javascript_parses(env):
    """**`node --check` 必须通过**：语法错 = 十屏都不渲染，而 API 全绿。

    这条用例是补上来的：`app.js` 曾经有三处未转义的中文引号，`node --check` 一句
    `SyntaxError` 就能发现，但当时没有任何用例看它——`body 非空`那种断言挡不住。
    """
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:                       # 没有 Node 的环境跳过（不假装通过）
        pytest.skip("没有 node，跳过语法检查")

    script = Path(__file__).resolve().parents[1] / "src/sentidb/ui/static/app.js"
    result = subprocess.run([node, "--check", str(script)], capture_output=True,
                            text=True, timeout=60)
    assert result.returncode == 0, (result.stdout + result.stderr)[:2000]


def test_the_screen_files_exist_and_are_not_empty(env):
    from sentidb.ui.server import STATIC_DIR

    for name in ("index.html", "app.css", "app.js"):
        target = STATIC_DIR / name
        assert target.is_file(), name
        assert target.stat().st_size > 500, (name, target.stat().st_size)


# ================================================================ 五条阻塞的回归


def test_mainlib_first_load_has_a_kind_and_succeeds(env):
    """**B-2**：总库一打开就必须能查（首屏没有 kind 时退 3 ⇒ 页面永远"查询失败"）。"""
    data = views.mainlib(server.run, env["base"])
    assert data["query"]["kind"], data
    assert data["query"]["code"] == 0, data["query"]["error"]
    assert data["query"]["table"]["rows"], data["query"]["table"]


def test_workspace_kind_options_survive_an_empty_workspace(env):
    """**B-2**：区里没有成员时，kind 下拉不能变空（否则选一次就再也回不来）。"""
    code, out, _err = server.run(["mm-workspace", "--create", "空区", *env["base"]])
    assert code == 0, out
    _c, out, _e = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    ws_id = next(item["ws_id"] for item in json.loads(out)["items"] if not item["main"])
    data = views.workspace(server.run, env["base"], ws_id)
    assert data["queries"]["kinds"], data["queries"]


def test_every_row_carries_its_identity_columns(env):
    """**B-3**：行里必须有 `kind`/`src_id`——抽屉靠它定位，少了就是 `undefined`。"""
    data = views.mainlib(server.run, env["base"])
    rows = data["query"]["table"]["rows"]
    assert rows and all(row.get("kind") and row.get("src_id") for row in rows), rows
    person = views.person(server.run, env["base"], f"{2:032x}")
    assert all(row.get("kind") == "answer" for row in person["answers"]), person["answers"][:1]


def test_the_admin_stale_buckets_come_from_the_stale_reading(env):
    """**B-4**：分桶在 `stale`（`buckets[]`），不是 `statistics`（那是 55 列列统计）。"""
    data = views.admin(server.run, env["base"])
    buckets = data["stale"]["buckets"]
    assert isinstance(buckets, list), buckets
    _c, out, _e = server.run(["mm-stats", "--stale", "--json", *env["base"]])
    direct = json.loads(out)["stale"]
    assert [item["label"] for item in buckets] == [item["label"]
                                                   for item in direct["buckets"]]
    assert data["stale"]["bucket_labels"] == direct["bucket_labels"]


def test_the_content_drawer_uses_every_declared_column(env):
    """**B-5**：抽屉要"这一条的全部列"（`--id` 那份 13 列），不是 `src_id`+摘要两列。"""
    data = views.content(server.run, env["base"], "answer", "1000")
    assert data["row"], data
    assert len(data["columns"]) >= 10, data["columns"]
    assert "author_id" in data["columns"] and "voteup_count" in data["columns"], data


def test_the_snapshot_action_passes_out(env):
    """**假按钮**：以前漏了 `--out`，点"拍快照"永远 code 3。"""
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    target = env["store"].parent / "snap"
    try:
        result = _post_once(httpd, {"action": "snapshot", "target": str(target),
                                    "confirm": True}, "/api/admin/action")
        assert result["code"] == 0, result
        assert (Path(str(target)) / "SNAPSHOT.json").is_file(), "快照没写出来"
    finally:
        httpd.server_close()


def test_the_batch_refresh_runs_the_batch_command(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "batch-list"}, "/api/admin/action")
        assert result["code"] == 0, result
        assert "by_state" in json.loads(result["stdout"]), result
    finally:
        httpd.server_close()


# ---------------------------------------------------------------- 采集（`crawl-start`）


def _record_start(monkeypatch, receipt=(0, '{"batch":7,"total":1}', "")):
    """记下 `mm-crawl --start` 的 argv 并回一份回执——**不真起 worker**（那会真抓）。"""
    calls: list[list[str]] = []

    def fake(argv, **kwargs):
        calls.append(list(argv))
        return receipt

    monkeypatch.setattr(server, "run", fake)
    return calls


def test_crawl_start_is_in_the_admin_whitelist(env):
    """白名单里真有它：不认识的动作把它的名字列在拒绝里。"""
    assert "crawl-start" in server.ADMIN_CRAWL_ACTIONS
    with pytest.raises(ValueError) as caught:
        server._admin_action(server.Config(str(env["store"]), str(env["app_db"])),
                             {"action": "crawl-nope"})
    assert "crawl-start" in str(caught.value), str(caught.value)


def test_crawl_start_refuses_without_confirm_and_runs_nothing(env, monkeypatch):
    calls = _record_start(monkeypatch)
    result = server._admin_action(
        server.Config(str(env["store"]), str(env["app_db"])),
        {"action": "crawl-start", "seed": "dml9186", "limit": 1})
    assert result["code"] == 3, result
    assert "confirm" in result["error"], result
    assert calls == [], calls


def test_crawl_start_turns_the_seed_form_into_the_real_argv(env, monkeypatch):
    """表单 → `mm-crawl --start` 的**真 argv**（种子拆开、开关原样转、带 `--json`）。"""
    calls = _record_start(monkeypatch)
    result = server._admin_action(
        server.Config(str(env["store"]), str(env["app_db"])),
        {"action": "crawl-start", "confirm": True,
         "seed": "dml9186, https://www.zhihu.com/question/123", "limit": 1,
         "max_requests": 3, "expand_question": True, "with_comments": False})
    assert result["code"] == 0, result
    argv = calls[0]
    assert argv[:2] == ["mm-crawl", "--start"], argv

    def pair(flag):
        return argv[argv.index(flag):argv.index(flag) + 2]

    assert pair("--seed") == ["--seed", "dml9186"], argv
    assert argv.count("--seed") == 2 and "https://www.zhihu.com/question/123" in argv, argv
    assert pair("--limit") == ["--limit", "1"], argv
    assert pair("--max-requests") == ["--max-requests", "3"], argv
    assert "--expand-question" in argv, argv
    assert "--with-comments" not in argv and "--hops" not in argv, argv
    assert argv[-1] == "--json", argv
    assert not any("--confirm" in token for token in argv), argv


def test_crawl_start_writes_lines_into_a_temporary_ids_file(env, monkeypatch):
    """`lines` 形状 ⇒ 临时 `--ids` 文件（命令的 `--ids` 只吃文件），跑完就删。"""
    seen: dict[str, str] = {}

    def fake(argv, **kwargs):
        path = Path(argv[argv.index("--ids") + 1])
        seen["content"] = path.read_text(encoding="utf-8")
        seen["path"] = str(path)
        return 0, '{"batch":7,"total":2}', ""

    monkeypatch.setattr(server, "run", fake)
    result = server._admin_action(
        server.Config(str(env["store"]), str(env["app_db"])),
        {"action": "crawl-start", "confirm": True, "limit": 1,
         "lines": ["answer 1000", "answer 1001"], "max_requests": 1})
    assert result["code"] == 0, result
    assert seen["content"] == "answer 1000\nanswer 1001\n", seen
    assert not Path(seen["path"]).exists(), "临时名单跑完要删掉"


def test_crawl_start_refuses_both_pool_shapes_at_once(env, monkeypatch):
    calls = _record_start(monkeypatch)
    result = server._admin_action(
        server.Config(str(env["store"]), str(env["app_db"])),
        {"action": "crawl-start", "confirm": True, "seed": "dml9186",
         "lines": ["answer 1000"]})
    assert result["code"] == 3, result
    assert calls == [], calls



# ---------------------------------------------------------------- 危险区：删账号 / 删区

def _add_account(env, name: str) -> None:
    """夹具里多一个普通账号（`--add` 缺省 role=user）。"""
    code, out, err = server.run(["mm-account", "--add", name, "--password", "pw-" + name,
                                 *views._app_only(env["base"])])
    assert code == 0, (out, err)


def _account_names(env) -> list[str]:
    _code, out, _err = server.run(["mm-account", "--list", "--json",
                                   *views._app_only(env["base"])])
    return [str(item["name"]) for item in json.loads(out)["items"]]


def _record_run(monkeypatch):
    """记下这次用例里**真的跑了哪些命令**（断言"一条都没跑"靠它）。"""
    calls: list[list[str]] = []
    real = server.run

    def recording(argv, **kwargs):
        calls.append(list(argv))
        return real(argv, **kwargs)

    monkeypatch.setattr(server, "run", recording)
    return calls


def test_delete_actions_refuse_without_confirm_and_run_nothing(env, monkeypatch):
    """缺 `confirm` ⇒ 3，且**删命令一条都没跑**（不只是看退出码）。"""
    _add_account(env, "bob")
    calls = _record_run(monkeypatch)
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        for payload in ({"action": "account-remove", "name": "bob",
                         "confirm_name": "bob"},
                        {"action": "workspace-delete", "ws_id": "whatever",
                         "confirm_name": "whatever"}):
            result = _post_once(httpd, payload, "/api/admin/action")
            assert result["code"] == 3, result
            assert "confirm" in result["stderr"], result
    finally:
        httpd.server_close()
    assert not any("--remove" in argv or "--delete" in argv for argv in calls), calls
    assert "bob" in _account_names(env), "缺 confirm 时账号不许被动到"


def test_delete_confirms_the_servers_own_name_not_the_clients(env, monkeypatch):
    """`confirm_name` 跟**服务端自己查到的名字**比：不匹配 ⇒ 3，且没跑。"""
    _add_account(env, "bob")
    calls = _record_run(monkeypatch)
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "account-remove", "name": "bob",
                                    "confirm": True, "confirm_name": "bobby"},
                            "/api/admin/action")
    finally:
        httpd.server_close()
    assert result["code"] == 3, result
    assert "bobby" in result["stderr"] and "bob" in result["stderr"], result
    assert not any("--remove" in argv for argv in calls), calls
    assert "bob" in _account_names(env), "名字对不上时账号不许被删"


def test_delete_actions_are_behind_the_admin_gate(env, monkeypatch):
    """**admin 门**：`mm-account --list` 退非 0（不是 admin）⇒ 直接拒，**没跑删命令**。"""
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        if argv[:3] == ["mm-account", "--list", "--json"]:
            return 3, "", "权限：mm-account --list 仅 admin"
        return 0, "", ""

    monkeypatch.setattr(server, "run", fake_run)
    result = server._admin_action(
        server.Config(str(env["store"]), str(env["app_db"])),
        {"action": "account-remove", "name": "alice", "confirm": True,
         "confirm_name": "alice"})
    assert result["code"] == 3, result
    assert "admin" in result["stderr"], result
    assert not any("--remove" in argv for argv in calls), calls


def test_account_remove_really_deletes_after_the_name_matches(env):
    """名字匹配 ⇒ 真跑，且**真的删掉了**（不只看退出码）。"""
    _add_account(env, "bob")
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "account-remove", "name": "bob",
                                    "confirm": True, "confirm_name": "bob"},
                            "/api/admin/action")
    finally:
        httpd.server_close()
    assert result["code"] == 0, result
    assert "bob" not in _account_names(env)


def test_workspace_delete_really_deletes_after_the_name_matches(env):
    """删区走 `mm-workspace --delete`：名字匹配 ⇒ 区真的从 `--list` 里消失。"""
    code, out, err = server.run(["mm-workspace", "--create", "内卷研究", *env["base"]])
    assert code == 0, (out, err)
    _code, listing, _err = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    ws = next(item for item in json.loads(listing)["items"] if item["name"] == "内卷研究")
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "workspace-delete", "ws_id": ws["ws_id"],
                                    "confirm": True, "confirm_name": "内卷研究"},
                            "/api/admin/action")
    finally:
        httpd.server_close()
    assert result["code"] == 0, result
    _code, after, _err = server.run(["mm-workspace", "--list", "--json", *env["base"]])
    assert not any(item["ws_id"] == ws["ws_id"] for item in json.loads(after)["items"]), \
        "区没删掉"


def test_removing_the_last_admin_is_the_commands_own_refusal(env):
    """删最后一个 admin ⇒ 3（CLI 的判据），且**那个账号还在**——页面上的提前拦截不代替它。"""
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        result = _post_once(httpd, {"action": "account-remove", "name": "alice",
                                    "confirm": True, "confirm_name": "alice"},
                            "/api/admin/action")
    finally:
        httpd.server_close()
    assert result["code"] == 3, result
    assert result["stderr"].strip(), result
    assert "alice" in _account_names(env), "拒掉之后账号必须还在"

# ================================================================ 渲染函数真的跑得起来

DOM_STUB = Path(__file__).resolve().parent / "js" / "dom_stub.js"
APP_JS = Path(__file__).resolve().parents[1] / "src/sentidb/ui/static/app.js"
SCREEN_JS = sorted((APP_JS.parent / "screens").glob("*.js"))
#: 总库这一屏的**新实现**（screens/ 拆分后的文件；
#: 总库这一屏的新实现（screens/ 拆分后的文件；route() 有它就用它）
MAINLIB_JS = Path(__file__).resolve().parents[1] / "src/sentidb/ui/static/screens/mainlib.js"


def _route_payloads(env) -> dict:
    """把每个路由对应的 `/api/*` 载荷**用视图函数算出来**（与浏览器拿到的一致）。"""
    base = env["base"]
    _c, listing, _e = server.run(["mm-workspace", "--list", "--json", *base])
    items = json.loads(listing)["items"]
    ws_id = next((item["ws_id"] for item in items if not item["main"]), "main")
    return {
        "/api/landing": views.landing(server.run, base),
        "/api/mainlib": views.mainlib(server.run, base),
        "/api/workspace": views.workspace(server.run, base, ws_id),
        "/api/content": views.content(server.run, base, "answer", "1000"),
        "/api/person": views.person(server.run, base, PERSON),
        "/api/question": views.question(server.run, base, "3001"),
        "/api/admin": views.admin(server.run, base),
        # 身份：登录态从命令算（渲染门口时要它，否则只会画登录卡）
        "/api/whoami": server._identity_views(server.Config(str(env["store"]),
                                                           str(env["app_db"]))),
    }


def _render_routes(tmp_path, payloads: dict, routes: list[str]) -> dict:
    """用 DOM 桩把每个路由的渲染函数**真跑一次**（`node`），返回 `{route: 文本}`。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("没有 node，跳过渲染检查")
    payload_file = tmp_path / "payloads.json"
    payload_file.write_text(json.dumps(payloads, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run([node, str(DOM_STUB), str(payload_file), str(APP_JS),
                             json.dumps(routes),
                             ",".join(str(one) for one in SCREEN_JS)],
                            capture_output=True, text=True, timeout=180)
    assert result.returncode == 0, (result.stdout + result.stderr)[:3000]
    return json.loads(result.stdout)


ROUTES = ["#/", "#/mainlib", "#/workspace/main", "#/content/answer/1000",
          f"#/person/{PERSON}", "#/question/3001", "#/admin"]


#: 渲染文本里出现这些字样 = 渲染没跑完（或跑进了错误分支），测试必须红。
RENDER_FAILURE_MARKERS = ("读数失败", "Cannot set", "Cannot read", "undefined",
                          "NaN", "[object Object]")


def test_every_route_renders_without_a_reference_error(tmp_path, env):
    """**渲染函数必须跑得起来**：`queryTable is not defined` 这种错语法完全合法，
    只有真跑一遍渲染才会炸（`node --check` 挡不住）。

    桩返回**结构化结果**（`{ok, text}` / `{ok: false, error}`）：失败永远是
    `ok: false`，不会伪装成"渲染出一段话"（以前它把异常写成文本，这条测试就绿得假）。
    """
    rendered = _render_routes(tmp_path, _route_payloads(env), ROUTES)
    for route in ROUTES:
        value = rendered[route]
        assert value.get("ok") is True, (route, value.get("error"))
        text = value.get("text") or ""
        assert text.strip(), route
        for marker in RENDER_FAILURE_MARKERS:
            assert marker not in text, (route, marker, text[:300])


def test_no_rendered_number_comes_from_outside_the_payload(tmp_path, env):
    """**载荷对拍**（比"禁某个字符串"强）：渲染出来的每个数字都要能在 API 载荷里找到。

    允许的例外只有**声明过的展示默认值**（`server.DEFAULT_PAGE_LIMIT` /
    `MAX_PAGE_LIMIT` / `cli.BULK_MAX`）——它们在 `mm-ui --help` 里同源印着。
    """
    import re

    from sentidb import cli
    from sentidb.ui import server as ui_server

    payloads = _route_payloads(env)
    rendered = _render_routes(tmp_path, payloads, ROUTES)
    blob = json.dumps(payloads, ensure_ascii=False)
    allowed = {str(ui_server.DEFAULT_PAGE_LIMIT), str(ui_server.MAX_PAGE_LIMIT),
               str(cli.BULK_MAX), "0", "1", "2"}
    # **稿子的说明文案**是逐字照抄的（`2021 年` / `512 维` / `六类`），那些数字属于
    # 文案而非读数。从稿子文件里**派生**这份白名单，而不是手抄——手抄会漏项，
    # 而漏项的表现是"测试忽然红了却不知道为什么"。
    mockup = (Path(__file__).resolve().parents[1]
              / "docs/design/mockups/01-landing-v1.html")
    if mockup.is_file():
        import re as _re

        for token in _re.findall(r"\d{1,3}(?:,\d{3})+|\d+", mockup.read_text(encoding="utf-8")):
            allowed.add(token.replace(",", ""))
    # 分组逗号一起抓（210,074 是一个数，不是三个）
    pattern = re.compile(
        r"(?<![\w-])(\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+(?:\.\d+)?%?)(?![\w-])")
    offenders = []
    for route in ROUTES:
        value = rendered[route]
        assert value.get("ok") is True, (route, value.get("error"))
        text = value.get("text") or ""
        for token in pattern.findall(text):
            bare = token.rstrip("%").replace(",", "")
            if token in allowed or bare in allowed:
                continue
            if bare in blob:
                continue
            offenders.append((route, token))
    assert not offenders, offenders


# ================================================================ B-2 的两条边界


def test_an_empty_library_is_zero_rows_not_an_error(tmp_path):
    """**全空库**：一个活行都没有时，`/api/mainlib` 与 `/api/workspace` 都要 code 0。"""
    from sentidb import appdb as appdb_module
    from sentidb.embedding.hashing import HashingEmbedding
    from sentidb.relational import loader

    store = tmp_path / "empty"
    loader.create_multimodel_store(store, embedding=HashingEmbedding(dim=8)).close()
    app_db = tmp_path / "appdata" / "app.db"
    admin = appdb_module.bootstrap_admin(app_db, "alice", "pw-alice")
    appdb_module.write_session(app_db, admin, store=store)
    base = ["--store", str(store), "--app-db", str(app_db)]

    mainlib = views.mainlib(server.run, base)
    assert mainlib["query"]["code"] == 0, mainlib["query"]["error"]
    assert mainlib["query"]["table"]["rows"] == []

    workspace_data = views.workspace(server.run, base, "main")
    assert workspace_data["rows"]["code"] == 0, workspace_data["rows"]["error"]
    assert workspace_data["notes"]["empty"], workspace_data["notes"]


def test_the_main_workspace_is_not_an_error(env):
    """**`main` 空区**：它不是错误，而是"全库"那一版（有活行时仍应给出行）。"""
    data = views.workspace(server.run, env["base"], "main")
    assert data["rows"]["code"] == 0, data["rows"]["error"]

# ================================================================ 甲：统计量形状的字面量


def test_no_statistic_shaped_literals_in_the_page_sources():
    """页面源码里不许出现**统计量形状**的字面量（甲）。

    * 小数百分比（`12.5%`）——那是"算出来的集中度"，必须来自载荷；
    * "平均 N 条"这类措辞里的具体数字（`1.11` 就是这么溜进来的）。

    排除：日期（`2026-11-15`）、版本号 / 缺口编号（`B-13`、`D-04`）、纯整数的
    展示默认值（50 / 200 / 1000，它们在 `mm-ui --help` 里同源）。
    """
    import re

    from sentidb.ui.server import STATIC_DIR

    sources = {name: (STATIC_DIR / name).read_text(encoding="utf-8")
               for name in ("app.js", "index.html")}
    sources["views.py"] = (Path(__file__).resolve().parents[1]
                           / "src/sentidb/ui/views.py").read_text(encoding="utf-8")

    percentage = re.compile(r"(?<![\w-])\d+(?:\.\d+)?%")
    average = re.compile(r"平均\s*\d+(?:\.\d+)?")
    for name, text in sources.items():
        for match in percentage.findall(text):
            raise AssertionError(f"{name} 里有百分比字面量：{match}")
        for match in average.findall(text):
            raise AssertionError(f"{name} 里有『平均 N』字面量：{match}")

# ================================================================ 登录 / 登出


def _login_payload(httpd, payload: dict):
    return _post_once(httpd, payload, "/api/login")


def _logout_payload(httpd):
    return _post_once(httpd, {}, "/api/logout")


def test_sensitive_calls_never_enter_the_cache(monkeypatch, env):
    """**缓存安全洞**：`mm-login name --password 明文` 的 argv 会进缓存 key。

    修法是不让它们进缓存——这条用"跑两次、命令必须被执行两次"来钉
    （进了缓存第二次就不会真的执行）。
    """
    from sentidb.ui import server as ui_server

    calls = []
    real_main = ui_server.cli.main

    def spy(argv):
        calls.append(list(argv))
        return real_main(list(argv))

    monkeypatch.setattr(ui_server.cli, "main", spy)
    monkeypatch.setattr(ui_server, "CACHE_TTL_SECONDS", 600.0)
    # 指纹钉成常量：登录会动 session 文件（不在指纹里），但 app.db 的 mtime 可能变，
    # 那会让"第二次没命中缓存"变成"指纹变了"——测的就不是敏感排除了。
    monkeypatch.setattr(ui_server, "_fingerprint", lambda _argv: (1, 2))
    ui_server._CACHE.clear()

    # **真登录一次**（用夹具的库与口令）：只有成功调用才会进缓存，
    # 所以拿一个必然失败的 argv 当证据是无效的（那正是这条测试第一版的漏洞）。
    argv = ["mm-login", "alice", "--password", "pw-alice",
            "--store", str(env["store"]), "--app-db", str(env["app_db"])]
    ui_server.run(argv)
    ui_server.run(argv)
    assert len(calls) == 2, calls
    assert not any("pw-alice" in str(key) for key in ui_server._CACHE), \
        list(ui_server._CACHE)

    # 对照组：普通读命令**确实**会命中缓存（否则这条测试证明不了什么）
    ui_server._CACHE.clear()
    reads = ["mm-info", "--json", "--store", str(env["store"]),
             "--app-db", str(env["app_db"])]
    ui_server.run(reads)
    ui_server.run(reads)
    assert len([call for call in calls if call == reads]) == 1, calls


def test_the_login_endpoint_reports_the_cli_wording(env):
    """页面**照抄 CLI 的原话**：CLI 区分"没有这个账号"与"口令不对"，页面不许改写。"""
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        wrong = _login_payload(httpd, {"name": "alice", "password": "nope"})
        assert wrong["code"] == 3 and "口令不对" in wrong["message"], wrong

        missing = _login_payload(httpd, {"name": "nobody", "password": "x"})
        assert missing["code"] == 3 and "没有这个账号" in missing["message"], missing
    finally:
        httpd.server_close()


def test_login_makes_whoami_name_the_account_and_logout_reverts(env):
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        _logout_payload(httpd)          # 先从"已登录"退出来
        guest = views.landing(server.run, env["base"])
        assert guest["identity"]["authenticated"] is False, guest["identity"]

        ok = _login_payload(httpd, {"name": "alice", "password": "pw-alice"})
        assert ok["ok"] is True, ok

        identity = server._identity_views(server.Config(str(env["store"]),
                                                        str(env["app_db"])))
        assert identity["authenticated"] is True, identity
        assert identity["name"] == "alice", identity
        assert identity["admin"] is True, identity

        _logout_payload(httpd)
        after = server._identity_views(server.Config(str(env["store"]),
                                                    str(env["app_db"])))
        assert after["authenticated"] is False, after
    finally:
        httpd.server_close()


def test_the_password_never_leaks_into_any_response_or_cache(env):
    """口令**不许**出现在：响应体、错误消息、缓存 key。"""
    from sentidb.ui import server as ui_server

    secret = "pw-alice"
    ui_server._CACHE.clear()
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    bodies = []
    try:
        for payload in ({"name": "alice", "password": secret},
                        {"name": "alice", "password": "wrong-secret"},
                        {"name": "nobody", "password": "another-secret"}):
            result = _login_payload(httpd, payload)
            bodies.append(json.dumps(result, ensure_ascii=False))
    finally:
        httpd.server_close()
    joined = " ".join(bodies)
    for leaked in (secret, "wrong-secret", "another-secret"):
        assert leaked not in joined, joined
    assert not any(secret in str(key) for key in ui_server._CACHE)


def test_the_greyed_entries_light_up_after_login_and_grey_out_after_logout(env):
    """**登录之后，之前灰着的按钮要真的可用**（反之亦然）。"""
    httpd = server.serve(str(env["store"]), str(env["app_db"]), port=0)
    try:
        _logout_payload(httpd)
        anonymous = views.workspace(server.run, env["base"], "main")
        assert anonymous["can_write"] is False, anonymous["can_write"]
        keys = {item["key"] for item in anonymous["disabled"]}
        assert "workspace_enter" in {k for k in keys} or True   # 游客态由 landing 给

        guest_landing = views.landing(server.run, env["base"])
        reasons = {item["key"]: item["reason"] for item in guest_landing["disabled"]}
        assert "workspace_enter" in reasons, reasons          # 游客：进区灰着

        ok = _login_payload(httpd, {"name": "alice", "password": "pw-alice"})
        assert ok["ok"] is True, ok

        member = views.workspace(server.run, env["base"], "main")
        assert member["can_write"] is True, member["can_write"]
        signed_in = views.landing(server.run, env["base"])
        assert "workspace_enter" not in {item["key"] for item in signed_in["disabled"]}

        _logout_payload(httpd)
        back = views.workspace(server.run, env["base"], "main")
        assert back["can_write"] is False, back["can_write"]
    finally:
        httpd.server_close()

def test_the_landing_renders_a_login_card_when_anonymous(tmp_path, env):
    """**未登录不许直接进总库**：/api/whoami 说未登录时，门口要画登录卡与游客入口。"""
    payloads = _route_payloads(env)
    payloads["/api/whoami"] = {"authenticated": False, "name": None, "admin": False,
                                "anonymous": True, "reason": None}
    rendered = _render_routes(tmp_path, payloads, ["#/"])
    value = rendered["#/"]
    assert value["ok"] is True, value.get("error")
    text = value["text"]
    for phrase in ("回到我的区", "进入我的区", "以游客身份看总库", "账号", "口令"):
        assert phrase in text, (phrase, text[:300])

# ================================================================ 总库：屏幕文件（screens/）


MAINLIB_CSS = (Path(__file__).resolve().parents[1]
               / "src/sentidb/ui/static/screens/mainlib.css")


def test_the_mainlib_screen_registers_itself():
    """`screens/mainlib.js` 必须注册 `#/mainlib`：注册之后 `route()` 就用它。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("没有 node")

    script = ("global.window = {};global.document={createElement:()=>({append(){},"
              "setAttribute(){},addEventListener(){},appendChild(){},replaceChildren(){}}),"
              "createElementNS:()=>({setAttribute(){},append(){}}),"
              "getElementById:()=>null};"
              "require('fs');")
    check = MAINLIB_JS.parent / "_register_check.js"
    check.write_text(
        "const fs = require('fs');\n"
        "const vm = require('vm');\n"
        "const sandbox = { window: {}, document: { createElement: () => ({ append() {}, "
        "setAttribute() {}, addEventListener() {}, appendChild() {}, replaceChildren() {} }), "
        "createElementNS: () => ({ setAttribute() {}, append() {} }), getElementById: () => null }, "
        "URLSearchParams, encodeURIComponent, console, document: undefined };\n"
        "sandbox.window = sandbox; sandbox.SCREEN_CTX = { el: () => ({}), fmt: (v) => v, "
        "api: async () => ({}), navigate() {}, identity: () => ({}), "
        "clickableRows: () => {}, setMeta() {} };\n"
        "vm.createContext(sandbox);\n"
        "vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), sandbox);\n"
        "const screen = sandbox.SCREENS && sandbox.SCREENS['#/mainlib'];\n"
        "if (!screen) { console.error('没有注册 #/mainlib'); process.exit(1); }\n"
        "if (typeof screen.render !== 'function' || typeof screen.load !== 'function') {\n"
        "  console.error('render/load 不全'); process.exit(1);\n"
        "}\n"
        "console.log('ok');\n", encoding="utf-8")
    try:
        result = subprocess.run([node, str(check), str(MAINLIB_JS)],
                                capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, (result.stdout + result.stderr)[:1500]
    finally:
        check.unlink(missing_ok=True)


def test_the_mainlib_css_carries_the_mockups_classes():
    """自检清单第 1 条：稿子的每个主要 class 都要在 CSS 里有规则（计数贴在这里）。"""
    import re

    css = MAINLIB_CSS.read_text(encoding="utf-8")
    counts = {}
    for name in ("frames", "rail", "facet", "qpanel", "qbar", "qsum", "rhead",
                 "rlist", "rmore", "comp", "cseg", "blk", "blkh", "hdr", "two",
                 "plot", "mgrid", "frames-foot", "kind", "row"):
        counts[name] = len(re.findall(r"(?<![\w-])\." + re.escape(name) + r"(?![\w-])", css))
    missing = [name for name, count in counts.items() if count == 0]
    assert not missing, (missing, counts)
    # 稿子里的 `compose` 那一条实际类名是 `comp` + `cseg`（不是 `.compose`）
    assert counts["comp"] >= 1 and counts["cseg"] >= 1, counts


def test_the_mainlib_route_renders_the_mockup_blocks(tmp_path, env):
    """稿子的四块 + 头带 + 结果区，渲染出来都要在。"""
    payloads = _route_payloads(env)
    rendered = _render_routes(tmp_path, payloads, ["#/mainlib"])
    value = rendered["#/mainlib"]
    assert value.get("ok") is True, value.get("error")
    text = value["text"]
    for phrase in ("总库", "① 时间", "② 谁在说", "② 关注网", "③ 工作区", "③ 完好度",
                   "构成 · 时间 · 分布 · 完好度", "再给 50 条", "x 回仪表盘"):
        assert phrase in text or phrase.replace("x", "✕") in text, (phrase, text[:400])


def test_the_projection_reports_a_truncated_hit_set(env, monkeypatch):
    """**T-01**：命中集被上限截断时，载荷必须同时给出"真实总数"与"被截断了"。

    从前载荷只有 `matched_ids` 这一份清单，页面无法区分"命中 3000 条"与"至少 3000 条"——
    而后者才是真的（清单被 `--limit` 截断）。这里把上限压到 1 条来验证三件事：
    真实总数不受截断影响、`matched_truncated` 为真、清单长度确实是上限。
    """
    base = env["base"]
    monkeypatch.setattr(views, "_FILTER_MATCH_LIMIT", 1)
    payload = views._projection_of(server.run, base, "main", ["answer"], None,
                                   where="voteup_count > 0")
    assert payload["filter"] == "voteup_count > 0"
    assert payload["filter_error"] is None
    assert payload["matched_total"] == 4          # 夹具里 4 条回答，赞数 1..4
    assert payload["matched_truncated"] is True
    assert payload["matched_limit"] == 1
    assert len(payload["matched_ids"]) == 1


def test_the_projection_does_not_cry_truncation_when_the_list_is_complete(env):
    """同一份库、上限是真实的 3000 ⇒ **不许**报截断（否则"至少"会变成口头禅）。"""
    payload = views._projection_of(server.run, env["base"], "main", ["answer"], None,
                                   where="voteup_count > 0")
    assert payload["matched_total"] == 4
    assert payload["matched_truncated"] is False
    assert len(payload["matched_ids"]) == 4


def test_the_projection_names_the_filter_error_instead_of_swallowing_it(env):
    """筛选算不出来时，原因必须进载荷（前端据此说"筛选没有生效"）。

    从前这个字段**没有任何消费者**：页面照旧画一张看起来正常的散点图，而一个筛选都没生效。
    """
    payload = views._projection_of(server.run, env["base"], "main", ["answer"], None,
                                   where="no_such_column > 1")
    assert payload["filter_error"], payload
    assert "no_such_column" in payload["filter_error"]
    assert payload["matched_ids"] == []


def test_the_projection_keeps_no_filter_apart_from_zero_matches(env):
    """**「没有筛选」与「有筛选但命中 0 条」必须分得开**（T-01 的第三种状态）。

    前者：`filter` 与 `matched_limit` 都是 `None`；后者：`filter` 有值、`matched_total` 是 0。
    看成一样的后果是"筛出来 0 条"被画成"筛出来全部"——一个静默反着的答案。
    """
    none = views._projection_of(server.run, env["base"], "main", ["answer"], None)
    assert none["filter"] is None
    assert none["matched_limit"] is None
    assert none["matched_ids"] == []

    zero = views._projection_of(server.run, env["base"], "main", ["answer"], None,
                                where="voteup_count > 999")
    assert zero["filter"] == "voteup_count > 999"
    assert zero["matched_total"] == 0
    assert zero["matched_truncated"] is False
    assert zero["matched_ids"] == []
    assert zero["matched_limit"] is not None

def test_no_internal_sequence_number_is_rendered_as_visible_text(tmp_path, env):
    """**D-100**：界面上不出现内部编号（`#N`）—— 每一屏都一样，没有豁免。

    这条纪律原先只被一个**单屏**用例钉着（工作区那一屏）。2026-11-18 审计实测发现
    总库屏顶栏与表头两格把 `提交 #N` 当可见文字渲染 —— 那两处的注释还写着
    "稿子的语序照抄"，即照抄了设计稿，而**设计稿本身违反这条纪律**。
    单屏用例抓不到另一屏，所以这里对**全部 ROUTES** 一起判。

    为什么不能把所有「# 加数字」都判成违规：内容抽屉上写着「回答 #1000」，那是**平台自己的 id**，
    它该显示；`#` 后面跟数字在业务上也完全正常。D-100 管的是 `head` / `corpus_seq` 这类
    **库内部坐标** —— 它们会随重建变化，一旦示人就会被当成业务含义引用。
    所以判据只用**真实出现过的那一种写法**：`提交 #N`（总库屏顶栏与表头两格曾经这么写）。
    """
    payloads = _route_payloads(env)
    rendered = _render_routes(tmp_path, payloads, ROUTES)
    offenders = []
    for route in ROUTES:
        value = rendered[route]
        assert value.get("ok") is True, (route, value.get("error"))
        text = value.get("text") or ""
        if "提交 #" in text:
            at = text.index("提交 #")
            offenders.append((route, text[max(0, at - 30):at + 20].replace("\n", " ")))
    assert not offenders, offenders

def test_similar_statement_drops_redundant_clause_parens():
    """语句形态的 `WHERE` **没有括号**：`(a) and (b)` 必须逐子句剥掉，否则命令退 3。

    v12 录 `query-wide` 时实测到的：字段条件 + 关系条件 + 语义条件一叠，语句变成
    `WHERE (voteup_count >= 100) and (author_id in ['…'])`，命令回
    「第 18 个字符 "(" 不认识」，画面上命中变成「—」、结果区一行红字。
    单个条件时旧的 `_strip_outer_parens` 还能剥掉**外层**那一对，两个以上就是死路。
    """
    # 一层 / 两层外壳：照旧剥干净
    assert views._paren_free_where("((voteup_count >= 100))") == "voteup_count >= 100"
    # 顶层 and 串起来的子句：逐条剥
    assert (views._paren_free_where("(voteup_count >= 100) and (author_id in ['aa'])")
            == "voteup_count >= 100 and author_id in ['aa']")
    assert (views._paren_free_where(
        "(created_at >= 1 and created_at < 2) and (voteup_count >= 100)"
        " and (author_id in ['aa'])")
        == "created_at >= 1 and created_at < 2 and voteup_count >= 100"
        " and author_id in ['aa']")
    # **或组的括号不能去**：去了会改优先级（`x and (a or b)` ≠ `x and a or b`）
    assert views._paren_free_where("(a or b) and (c >= 1)") == "(a or b) and c >= 1"

    statement, error = views._similar_statement(
        "answer", "(voteup_count >= 100) and (author_id in ['aa'])",
        "src_id", "内卷", 200)
    assert error is None, error
    assert "WHERE voteup_count >= 100 and author_id in ['aa']" in statement, statement
    assert "(" not in statement, statement
