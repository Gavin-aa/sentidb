"""命令层鉴权骨架（线 6 / T-d）：`mm-*` 一律要求登录 + 唯一库打开入口 + 逐行命令表。

## 为什么这组判据必须既有**行为**又有**结构**

* **行为**：未登录 / 过期 / 绑错库 / 不是 admin 的每一条都要**当场 3**，且文案说得出
  下一步（`mm-login` / 换个人）。只断"至少拦了一条"不够——漏掉某一个 handler 的后果是
  那条命令**匿名可用**，而其它命令的用例全绿。
* **结构**：`MultiModelStore(` 只许出现在 `_open_mm_store` 里。**这是"漏拦"的根**：
  鉴权门挂在入口上，哪个 handler 自己 `MultiModelStore(args.store)` 就绕过了整道门，
  而它照样能查、照样退 0——行为判据只有真的漏掉那一条时才红。所以按 AST 数"每次构造
  在哪个函数里"，而不是数文本（文本里还有说明它自己）。

## 命令表按**注册表**遍历，不按名字写死

`--app-db` / `--store` / `--data-dir` 三条都从 `_build_parser()` 里遍历出来：写死今天
这六条名字的话，T-e…T-j 新造的命令**不受覆盖**，而它们的漏检正是"发版前全绿、上线后
匿名可写"的那种漏。**spec §6.1 的 15 行命令表**就是这几条的出处（需要语料的才要
`--store`，`mm-account` / `mm-logout` 除外）。
"""
from __future__ import annotations

import argparse
import ast
import inspect
import json
import re
import shutil
from pathlib import Path

import pytest

from conftest import answer_detail_object, user_profile_object

from sentidb import appdb
from sentidb import corpus
from sentidb import multimodel as mm
from sentidb.cli import main
from sentidb.embedding.hashing import HashingEmbedding
from sentidb.identity import EntityKey
from sentidb.relational import loader

ROOT = Path(__file__).resolve().parents[1]
CLI_SRC = ROOT / "src" / "sentidb" / "cli.py"

#: spec §1.1 / §6.1：授权模型**只**覆盖 `mm-` 前缀；这 17 条 doc 库命令不在模型内
#: （它们没有 `--app-db`，定位不到 session，边界仍是 OS 目录 ACL）。
DOC_COMMANDS = {
    "import", "analyze", "query", "search", "hybrid", "update", "delete", "info",
    "rebuild", "events", "timeline", "docs", "segments", "compact", "migrate",
    "explain", "relational",
}

#: spec §6.1：不打开语料库的 `mm-*`（`--store` 打 ✗）。
#: `mm-config` 与 `mm-quota` / `mm-audit` 同一格：只读写旁路库 `app.db` 的 `config` 表。
MM_WITHOUT_CORPUS = {"mm-account", "mm-logout", "mm-audit", "mm-quota", "mm-config"}

#: 身份机制本身：登录不能要求先登录；登出的两条出口（过期 / 身份不确定）恰恰要在
#: 没有有效身份时可用。`mm-account --init` 是引导的唯一豁免。
GATE_EXEMPT = {"mm-login", "mm-logout"}


# ---------------------------------------------------------------- 夹具与小工具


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
    """一个 `app.db`（alice=admin、bob=user，**默认没人登录**）+ 两个建好的多模型库。"""

    def __init__(self, app_db: Path, alice: int, bob: int,
                 store_a: Path, store_b: Path, cli) -> None:
        self.app_db = app_db
        self.alice = alice
        self.bob = bob
        self.store_a = store_a
        self.store_b = store_b
        self.cli = cli

    def login(self, principal_id: int, store: Path) -> None:
        """**真的**登录一次：走 `appdb` 的 API（`mm-login` 会打字，会污染输出断言）。

        **先删掉别人的 session**：命令层的身份是"恰好一个有效 session"（D-49），
        两份并存时任何命令都落"身份不确定"——不是本文件要测的那件事。
        """
        for other in appdb.session_principals(self.app_db):
            if other != principal_id:
                appdb.delete_session(self.app_db, other)
        appdb.write_session(self.app_db, principal_id, store=store)

    def run_mm_history(self, *extra: str) -> tuple[int, str, str]:
        return self.cli("mm-history", "question", "9001", "--store", str(self.store_a),
                        "--app-db", str(self.app_db), *extra)

    def account(self, *argv: str) -> tuple[int, str, str]:
        return self.cli("mm-account", *argv, "--app-db", str(self.app_db))

    def conn(self):
        return appdb.connect(self.app_db)


def _make_store(path: Path) -> Path:
    """一个**真的**多模型库：装载器那套模式（`user` 有 `url_token`）+ question 一条 + 一个用户。

    用 `loader.create_multimodel_store` 而不是裸 `MultiModelStore.create()`：默认模式里
    `user` **没有 `url_token`**，而 `mm-query` 的 `FOLLOWING` 要按它解析——拿一个没有
    那一列的模式去测权限，先撞上的是"库里没有这个 token"（1），不是权限矩阵。
    """
    model = HashingEmbedding(dim=4)
    store = loader.create_multimodel_store(path, embedding=model)
    store.put_row(EntityKey("user", f"{0x88:032x}"),
                  {"url_token": "someone", "name": "someone", "headline": "",
                   "follower_count": 0, "answer_count": 0})
    store.put(EntityKey("question", 9001),
              row={"title": "v1", "created_at": 1, "updated_at": 1},
              vector=[float(value) for value in model.embed(["v1"])[0]])
    store.close()
    return path


@pytest.fixture
def env(tmp_path, cli) -> Env:
    app_db = tmp_path / "appdata" / "app.db"
    alice = appdb.bootstrap_admin(app_db, "alice", "pw-alice")
    connection = appdb.connect(app_db)
    try:
        bob = appdb.create_principal(connection, "bob", "pw-bob")
        connection.commit()
    finally:
        connection.close()
    store_a = _make_store(tmp_path / "store-a")
    store_b = _make_store(tmp_path / "store-b")
    return Env(app_db=app_db, alice=alice, bob=bob, store_a=store_a, store_b=store_b,
               cli=cli)


def _subcommands() -> dict[str, argparse.ArgumentParser]:
    """注册表（名字 → parser）。argparse 唯一的枚举口，`test_cli.py` 用的是同一处。"""
    from sentidb import cli as cli_module

    for action in cli_module._build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("parser 里没有子命令注册表")


def _options(parser: argparse.ArgumentParser) -> set[str]:
    out: set[str] = set()
    for action in parser._actions:
        out |= set(action.option_strings)
    return out


def _mm_names() -> list[str]:
    names = sorted(name for name in _subcommands() if name.startswith("mm-"))
    assert names, "注册表里一条 mm-* 都没有——这条判据会在空集合上恒真"
    return names


def _store_arg(store: Path) -> list[str]:
    return ["--store", str(store)]


# ---------------------------------------------------------------- 命令表（逐行）


def test_every_mm_command_takes_app_db():
    """**每一条** `mm-*` 都接受 `--app-db`（逐条断言，不是"至少一个"）。

    spec §6.1："所有 `mm-` 命令都接受 `--app-db`（session 要它定位）"。红的样子：某条
    只挂 `--store` ⇒ `args.app_db` 不存在 ⇒ 鉴权门连"去哪个库找 session"都没有答案，
    而这条命令的其余判据（用 `--store` 跑通的那些）**全绿**。
    """
    subs = _subcommands()
    missing = sorted(name for name in _mm_names()
                     if "--app-db" not in _options(subs[name]))
    assert missing == [], f"这些 mm-* 没有 --app-db（session 定位不到）：{missing}"


def test_no_mm_command_takes_data_dir():
    """**一条都不许有** `--data-dir`（spec §6.1 的第二条判据）。

    它不是"少一个别名"：`--data-dir` 指向 doc 库那套门面，一个同时接受它与 `--store`
    的命令把"库域"这句话搅成了两种读法。红的样子：给任何一条 mm-* 挂上它 ⇒ 红。
    """
    subs = _subcommands()
    offenders = sorted(name for name in _mm_names()
                       if "--data-dir" in _options(subs[name]))
    assert offenders == [], f"这些 mm-* 挂了 --data-dir（库域被搅乱）：{offenders}"


def test_every_mm_command_that_needs_a_corpus_takes_store():
    """需要语料的 `mm-*` 要有 `--store`；`mm-account` / `mm-logout` 例外（spec §6.1）。

    只断"每条都有 `--app-db`"是不够的：一条只有 `--app-db` 的 `mm-query` 能过鉴权门，
    然后在"打开哪个库"上撞 AttributeError。红的样子：新命令漏挂 `--store` ⇒ 红。
    """
    subs = _subcommands()
    missing = sorted(name for name in _mm_names()
                     if name not in MM_WITHOUT_CORPUS
                     and "--store" not in _options(subs[name]))
    assert missing == [], f"这些 mm-* 需要语料但没有 --store：{missing}"


# ---------------------------------------------------------------- 结构：唯一库打开入口


def _multi_model_store_callers_from(source: str) -> dict[str, int]:
    """一段源码里每处 `MultiModelStore(...)` 构造**所在的函数**。

    **两种写法都要数**：`MultiModelStore(...)`（`ast.Name`）与 `multimodel.MultiModelStore(...)`
    （`ast.Attribute`）。只数前者的话，"用属性写法做变异"能**整片绕过**这条判据
    （实测：`multimodel.MultiModelStore(args.store)` 在只数 `ast.Name` 的版本下判据照绿）。
    """
    tree = ast.parse(source)
    callers: dict[str, int] = {}

    def is_construct(node: ast.Call) -> bool:
        func = node.func
        return ((isinstance(func, ast.Name) and func.id == "MultiModelStore")
                or (isinstance(func, ast.Attribute) and func.attr == "MultiModelStore"))

    def visit(node, owner: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            name = owner
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            elif isinstance(child, ast.Call) and is_construct(child):
                callers[name or "<module>"] = callers.get(name or "<module>", 0) + 1
            visit(child, name)

    visit(tree, None)
    return callers


def test_the_structural_probe_sees_both_name_and_attribute_forms():
    """**判据自己的判据**：两种构造写法都必须被数到（`ast.Name` + `ast.Attribute`）。

    红的样子：把 `is_construct` 里的 `ast.Attribute` 分支删掉 ⇒ 只数到 1 处 ⇒ 红。
    这条不依赖 `cli.py` 今天怎么写，所以它对"下一个人用属性写法绕过"也有效。
    """
    source = (
        "def _open_mm_store(a):\n"
        "    probe = MultiModelStore(a)\n"
        "    return probe\n"
        "\n"
        "def _cmd_mm_history(a):\n"
        "    return multimodel.MultiModelStore(a)\n"
    )
    assert _multi_model_store_callers_from(source) == {"_open_mm_store": 1,
                                                       "_cmd_mm_history": 1}


def test_the_only_place_that_constructs_a_multimodel_store_is_the_entry():
    """**handler 里 0 处**：每一处 `MultiModelStore(...)` 都在 `_open_mm_store` 里。

    "自己开库"是绕过唯一入口的**唯一**方式（绕过之后命令照样跑、照样 0）。所以判据按 AST
    数**构造发生在哪个函数**，不数字面量；`ast.Name` 与 `ast.Attribute` 两种写法都数
    （见 `_multi_model_store_callers_from` 的 docstring）。

    红的样子：`_cmd_mm_*` 里写一句 `MultiModelStore(args.store)` **或**
    `multimodel.MultiModelStore(args.store)` ⇒ 调用者集合里出现那个 handler ⇒ 红。

    ⚠️ 第二句钉的是**处数**（防"悄悄多一处构造"）：现在是 **3** 处——① 探维/唯一那一趟；
    ② 带模型真查那一趟；③ `recover="report"` 的**只读**句柄（只服务 `mm-stats` 的统计
    采集：采集器会在空库上懒建空段，正常句柄不行）。三处都在**同一个函数**里，所以
    "绕过入口"那条判据一个字没放松；处数仍然钉死，多一处就要有人回来解释它是干什么的。
    """
    callers = _multi_model_store_callers_from(CLI_SRC.read_text(encoding="utf-8"))
    assert set(callers) == {"_open_mm_store"}, (
        f"`MultiModelStore(` 只许在 `_open_mm_store` 里构造，实际：{callers}")
    assert callers["_open_mm_store"] == 3, (
        f"`_open_mm_store` 里应是 3 处（探维/唯一一趟 + 带模型真查 + report 只读句柄），"
        f"实际 {callers['_open_mm_store']} 处")


def test_current_session_is_resolved_in_exactly_one_place():
    """`current_session` 在 `cli.py` 里**只许有一处调用**（`_require_identity`）。

    R14 抓到的原状是"docstring 说只此一处、实际散着调"：`_open_mm_store` 自己调一次、
    `mm-logout` 再调一次 ⇒ 两处要各自记得传 `--store`，而"忘了传"的后果是**不校验
    store 绑定**（一个 app.db 服务多个库），没有任何东西会红。

    红的样子：任何 handler 里再写一句 `appdb.current_session(...)` ⇒ 计数变 2 ⇒ 红。
    """
    tree = ast.parse(CLI_SRC.read_text(encoding="utf-8"))
    callers: dict[str, int] = {}

    def visit(node, owner: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            name = owner
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            elif (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                  and child.func.attr == "current_session"):
                callers[name or "<module>"] = callers.get(name or "<module>", 0) + 1
            visit(child, name)

    visit(tree, None)
    assert callers == {"_require_identity": 1}, (
        f"current_session 只许在 `_require_identity` 里转调一次，实际：{callers}")


def test_the_gate_runs_before_the_store_is_opened(env):
    """未登录时**连库都不打开**：指向不存在的目录也只报"先登录"，目录也不被建出来。

    红的样子：把身份解析挪到开库之后 ⇒ 命令先把目录建出来（`MultiModelStore.__init__`
    会 `mkdir`）再报错，或者报出的是"库打不开"（1）而不是"先登录"（3）。
    """
    missing = env.store_a.parent / "not-a-store"
    code, out, err = env.cli("mm-query", "--store", str(missing),
                             "--app-db", str(env.app_db),
                             'FIND answer FOLLOWING "person-0" SIMILAR "x"')
    assert code == 3, err
    assert "登录" in err or "mm-login" in err, err
    assert not missing.exists(), "未登录的调用不许顺手把 store 目录建出来（开库发生在门之后）"


def test_the_gate_runs_before_statement_parsing_and_store_prechecks(env):
    """门排在**语句解析**与 `--store` 存在性检查之前（R3 的裁定）。

    两处预检原来都比门早，于是未登录的人先看到的是查询语言/库路径的细节：

    * `mm-query` 的 `parse_query` 在 handler 里 ⇒ 语句非法时先报「少了 FOLLOWING」；
    * `mm-history` 的 `--store` 存在性在 `_check_args` ⇒ 目录不存在时先报「store 不存在」。

    红的样子：把 `_require_mm_login` 挪回 handler（或挪到 `_check_args` 之后）⇒ 这两条都
    变成 1 + 别的话 ⇒ 红。
    """
    code, out, err = env.cli("mm-query", "--store", str(env.store_a),
                             "--app-db", str(env.app_db), "FIND nonsense")
    assert code == 3, err
    assert "登录" in err or "mm-login" in err, err

    missing = env.store_a.parent / "not-a-store"
    code, out, err = env.cli("mm-history", "question", "9001", "--store", str(missing),
                             "--app-db", str(env.app_db))
    assert code == 3, err
    assert "登录" in err or "mm-login" in err, err
    assert "store 不存在" not in err, f"未登录不该先看到库路径的细节：{err}"
    assert not missing.exists()


def test_a_wrong_store_path_is_refused_and_never_created(env):
    """**已登录**、但 `--store` 指向的目录**已经不在了** ⇒ **1**「store 不存在」，且**不建目录**。

    码是 **1**（`ValueError`）而不是 3（D-52）：这是**数据状态**（库可能还没建、或被移走），
    与 doc 库 `--data-dir` 不存在同一档；「没登录」才是写法问题（3，由门在更前面给出）。

    做法是"先绑对、再把目录删掉"：这样身份与绑定都对（`store_id` 是路径哈希），撞上的
    只剩"目录不在了"这一格——否则先报的会是 store 绑定不符，那测的是另一件事。
    三条需要语料的命令各一格：修在 `_open_mm_store` 开头那一处 `is_dir()`。

    红的样子：把那次 `is_dir()` 删掉 ⇒ `MultiModelStore.__init__` 的 `mkdir` 先把目录
    建出来、命令跑出一个空结果（0）⇒ 后两句红；把它改成 `UsageError` ⇒ 第一句红。
    """
    for index, argv in enumerate((["mm-query", 'FIND answer FOLLOWING "person-0" SIMILAR "x"'],
                                  ["mm-hybrid", "--follower", "alice", "--query", "数据库"],
                                  ["mm-history", "question", "9001"])):
        store = _make_store(env.store_a.parent / f"gone-{index}")
        env.login(env.alice, store)                     # 先绑到这个库
        shutil.rmtree(store)                            # 再把库目录删掉
        code, out, err = env.cli(*argv, "--store", str(store),
                                 "--app-db", str(env.app_db))
        assert code == 1, (argv, out, err)
        assert "store 不存在" in err, (argv, err)
        assert "用法错误" not in err, (argv, err)
        assert not store.exists(), f"{argv[0]}: 打错的路径不许被顺手建出来"


# ---------------------------------------------------------------- 行为：未登录 / 过期 / 绑错库


def test_unlogged_mm_commands_are_refused_with_the_next_step(env):
    """未登录跑 `mm-*`（除豁免三条）⇒ **3**，且文案说得出先 `mm-login`。

    逐条点名（不是"至少一条"）：漏掉哪一条，那一条就匿名可用。`mm-account` 的
    三个 admin 模式同样要 3——它们连"你是谁"都不知道，更不该去查角色。
    前置状态是 **`app.db` 存在**（`env` 已经引导过）：`app.db` 不存在时的话术是
    「先 `--init`」，那是 `tests/test_appdb.py` 里另一条判据的事。
    """
    cases = [
        (env.run_mm_history, ()),
        (env.cli, ("mm-query", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   'FIND answer FOLLOWING "person-0" SIMILAR "x"')),
        (env.cli, ("mm-hybrid", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--follower", "alice", "--query", "数据库")),
        (env.account, ("--add", "carol")),
        (env.account, ("--list",)),
        (env.account, ("--remove", "bob")),
        # 线 6 的两条成员命令（未登录时门先拦：连区都不用解析）
        (env.cli, ("mm-ws-add", "answer", "9001", "--store", str(env.store_a),
                   "--app-db", str(env.app_db))),
        (env.cli, ("mm-ws-remove", "answer", "9001", "--store", str(env.store_a),
                   "--app-db", str(env.app_db))),
        # 线 6 的三条语料命令（未登录时门先拦：连"主库有没有这个实体"都不查）
        (env.cli, ("mm-corpus-add", "answer", "9001", "--store", str(env.store_a),
                   "--app-db", str(env.app_db))),
        (env.cli, ("mm-corpus-update", "answer", "9001", "--store", str(env.store_a),
                   "--app-db", str(env.app_db))),
        (env.cli, ("mm-corpus-delete", "answer", "9001", "--yes",
                   "--store", str(env.store_a), "--app-db", str(env.app_db))),
        # 子项目 0.5 的只读命令（未登录时门先拦：连向量/边都不用读）
        (env.cli, ("mm-vector", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--vector", "1,0,0,0")),
        (env.cli, ("mm-graph", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--seed", "someone", "--hops", "1")),
        # 子项目 1.5 的整库冷备（未登录时门先拦：连快照目录都不用判空）
        (env.cli, ("mm-snapshot", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--out", str(env.store_a.parent / "snapshot-out"))),
        # 子项目 1.5 的结构读数（未登录时门先拦：连 head 都不用读）
        # `mm-stats` 在 N-09 的匿名白名单里 ⇒ 不在这份"必须拒"的清单里
        # 子项目 1.5 的阈值读写（未登录时门先拦：连角色都不用查）
        (env.cli, ("mm-config", "--app-db", str(env.app_db), "--list")),
        # 子项目 2 的两条只读命令（未登录时门先拦：连 head 与工作区都不用读）
        (env.cli, ("mm-status", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--kind", "question", "--src_id", "9001")),
        (env.cli, ("mm-version", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--kind", "question", "--src_id", "9001")),
        # 研究面的四条新命令（未登录时门先拦：连"这个库能回答什么"都不用读）
        # ⚠️ 逐条点名是这条判据的全部意义（见 docstring）：漏一条，那一条就匿名可用。
        (env.cli, ("mm-export", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--out", str(env.store_a.parent / "export-out"), "--kind", "answer")),
        (env.cli, ("mm-agg", "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--by", "kind")),
        # `mm-profile` / `mm-stats` 在 N-09 的匿名白名单里 ⇒ 不在这份"必须拒"的清单里
        (env.cli, ("mm-repro", "--stamp", str(env.store_a.parent / "artifact.csv"),
                   "--store", str(env.store_a), "--app-db", str(env.app_db),
                   "--command", "mm-relational")),
    ]
    # N-09：白名单那 4 条**相反**——未登录能跑（否则就是"漏掉一条 ⇒ 匿名可用"的反面）
    for command, argv in (("mm-info", []), ("mm-stats", []), ("mm-profile", []),
                          ("mm-relational", ["--kind", "answer", "--select", "src_id"])):
        code, out, err = _run_mm(env, command, *argv)
        assert code == 0, (command, out, err)

    for call, argv in cases:
        code, out, err = call(*argv)
        assert code == 3, (argv, out, err)
        assert "登录" in err or "mm-login" in err, (argv, err)


def test_expired_session_is_refused_at_the_command_layer(env, monkeypatch):
    """过期 ⇒ 3 且含 `session expired`（门用的是 `current_session` 的过期判定）。

    红的样子：门自己判"有没有文件"而不看 `expires_at` ⇒ 过期凭据照样放行（越权）。
    """
    monkeypatch.setenv(appdb.SESSION_TTL_ENV, "0")
    env.login(env.alice, env.store_a)
    code, out, err = env.run_mm_history()
    assert code == 3, err
    assert "session expired" in err, err


def test_a_session_bound_to_another_store_is_refused_at_the_command_layer(env):
    """session 绑的是 A，命令打 B ⇒ **3**（"一个 app.db 只服务一个库"）。

    红的样子：门解析身份时不传 `--store` ⇒ 这条会跑成功，而 `at_seq` / `request.seq`
    从此混在两个库的序号空间里，且**没有任何东西会报错**。
    """
    env.login(env.alice, env.store_a)
    code, out, err = env.cli("mm-history", "question", "9001", "--store", str(env.store_b),
                             "--app-db", str(env.app_db))
    assert code == 3, err
    assert "不是同一个" in err, err


def test_a_logged_in_admin_can_run_mm_history(env):
    """正路：登录 + 绑对库 ⇒ `mm-history` 照常 0（门不许把正常调用也拦下）。"""
    env.login(env.alice, env.store_a)
    code, out, err = env.run_mm_history()
    assert code == 0, err
    assert "question/9001" in out


# ---------------------------------------------------------------- mm-account 的模式与权限


def test_mm_account_init_is_the_only_login_free_path(env):
    """`--init` 免登录（仅空表）；表非空之后它拒（3），而 `mm-*` 仍然要登录。

    红的样子：`--init` 也挂上门 ⇒ 引导完第一个 admin 之后谁也进不来；或者表非空还允许
    `--init` ⇒ 任何人一条命令拿回管理员。
    """
    empty = env.app_db.parent / "empty" / "app.db"
    code, out, err = env.cli("mm-account", "--init", "root", "--password", "pw",
                             "--app-db", str(empty))
    assert code == 0, err
    code, out, err = env.cli("mm-account", "--init", "root2", "--password", "pw",
                             "--app-db", str(empty))
    assert code == 3, err
    # `--init` 之后仍然没有登录 ⇒ 该库上的 mm-* 还是 3
    code, out, err = env.cli("mm-history", "question", "9001", "--store", str(env.store_a),
                             "--app-db", str(empty))
    assert code == 3, err


def test_mm_account_admin_modes_refuse_a_user(env):
    """user 跑 `--add` / `--list` / `--remove` ⇒ **3**（spec §6.1：`mm-account` 仅 admin）。

    这条是权限矩阵里本 Task **能判**的两格（`mm-account --add` / `--remove`）；矩阵里
    另外三格（`mm-request --approve`/`--reject`、别人的区上的 `mm-ws-add`/`--remove`）
    依赖 T-f / T-g 才存在的命令 ⇒ 判据已在 T-f / T-g 落地：
    `tests/test_member.py`（别人的区）与 `tests/test_request.py`（审批那两格）。
    """
    env.login(env.bob, env.store_a)
    for argv in (["--add", "carol", "--password", "pw"],
                 ["--list"],
                 ["--remove", "bob"]):
        code, out, err = env.account(*argv)
        assert code == 3, (argv, out, err)
        assert "admin" in err, (argv, err)


def test_admin_can_add_list_and_remove_accounts(env):
    """admin 的三种模式都真的能用；`--list` 不打口令的任何一列。

    红的样子：`_require_admin` 写反（user 能过、admin 被拒）⇒ 这条与上面那条**同时红**
    （所以两条要一起看：只留一条的话，"角色判断恒拒"也能让上面那条绿）。
    """
    env.login(env.alice, env.store_a)
    # 一个模式都不给（**已登录**，所以走到 handler 的模式检查，不是门）：3 且点名四个模式
    code, out, err = env.account()
    assert code == 3, err
    assert "--init" in err and "--add" in err and "--remove" in err, err

    code, out, err = env.account("--add", "carol", "--password", "pw-carol")
    assert code == 0, err
    assert "carol" in out and "user" in out, out

    code, out, err = env.account("--list")
    assert code == 0, err
    for name in ("alice", "bob", "carol"):
        assert name in out, out
    assert "pw-carol" not in out and "pwd" not in out, "口令（连哈希）都不许出现在列表里"

    code, out, err = env.account("--remove", "carol")
    assert code == 0, err
    connection = env.conn()
    try:
        assert connection.execute(
            "SELECT 1 FROM principal WHERE name = 'carol'").fetchone() is None
    finally:
        connection.close()


def test_removing_the_last_admin_is_a_usage_error_and_the_row_stays(env):
    """删最后一个 admin ⇒ **3**，且那一行**还在**（否则库永久只能读）。

    红的样子：不判 admin 计数 ⇒ 删掉之后表仍非空、`--init` 永久失效、又没有任何 admin。
    """
    env.login(env.alice, env.store_a)
    code, out, err = env.account("--remove", "alice")
    assert code == 3, err
    assert "最后一个 admin" in err, err
    connection = env.conn()
    try:
        assert connection.execute(
            "SELECT role FROM principal WHERE name = 'alice'").fetchone() is not None
    finally:
        connection.close()


def test_mm_account_role_defaults_to_user_and_init_refuses_role(env):
    """`--add` 的 role 缺省 **user**；`--init` 不接受 `--role`（它建的**永远**是 admin）。

    红的样子：`--add` 不传 `--role` 时建出 admin ⇒ 缺省值静默提权；`--init alice --role
    user` 被静默忽略 ⇒ 用户以为建了普通账号、实际拿到管理员。这两条**退出码看不出来**
    （都是 0），只能看库里 `role` 那一列。
    """
    env.login(env.alice, env.store_a)
    assert env.account("--add", "carol", "--password", "pw")[0] == 0
    assert env.account("--add", "dave", "--password", "pw", "--role", "admin")[0] == 0
    connection = env.conn()
    try:
        roles = {row["name"]: row["role"] for row in
                 connection.execute("SELECT name, role FROM principal")}
    finally:
        connection.close()
    assert roles["carol"] == "user" and roles["dave"] == "admin", roles

    fresh = env.app_db.parent / "fresh" / "app.db"
    code, out, err = env.cli("mm-account", "--init", "root", "--password", "pw",
                             "--app-db", str(fresh), "--role", "user")
    assert code == 3, err
    assert "--role" in err, err
    assert not fresh.exists(), "被拒的 --init 不许建库文件"


def test_removing_a_nonexistent_account_is_a_usage_error_without_a_traceback(env):
    """`--remove <不存在的 id>` ⇒ **3**、无 Traceback，且**名字与 id 两条路径一致**。

    根因（R9）：`resolve_principal` 的**名字**路径查表、不存在就报 3；**数字**路径只校验
    类型就返回 id ⇒ `--remove 999` 拿到一个不存在的 id，随后在 `row["name"]` 上炸出
    `TypeError`（rc=1 + 栈）。两条路径必须是同一种失败方式——用户记错 id 与记错名字
    是同一类错，处置也一样（去 `--list` 看真实 id）。

    红的样子：`resolve_principal` 的数字分支不查存在性 ⇒ `--remove 999` 变 1 + Traceback ⇒ 红。
    """
    env.login(env.alice, env.store_a)
    for target in ("999", "nosuchname"):
        code, out, err = env.account("--remove", target)
        assert code == 3, (target, code, out, err)
        assert "没有这个账号" in err, (target, err)
        assert "Traceback" not in err, (target, err)


def test_mm_account_modes_are_mutually_exclusive(env):
    """同时给两个模式 ⇒ **3**（R10），不挑优先级、不静默忽略任何一个。

    不互斥时 `--add dave --remove bob` 会静默只加 dave、`--list --add erin` 会静默不建
    erin、`--init root --add x` 会静默只 init——三次都退 0，用户以为做了两件事。

    红的样子：去掉 `len(modes) > 1` 那段 ⇒ 三条都退 0 ⇒ 红；顺带钉住"什么也没做"：
    dave/erin 都没建、bob 还在。
    """
    env.login(env.alice, env.store_a)
    combinations = (("--add", "dave", "--remove", "bob"),
                    ("--list", "--add", "erin"),
                    ("--init", "root", "--add", "x"))
    for argv in combinations:
        code, out, err = env.account(*argv)
        assert code == 3, (argv, code, out, err)
        assert "只能选一个" in err, (argv, err)
        assert "Traceback" not in err, (argv, err)

    connection = env.conn()
    try:
        names = {row["name"] for row in connection.execute("SELECT name FROM principal")}
    finally:
        connection.close()
    assert names == {"alice", "bob"}, f"被拒的组合不许留下任何副作用：{names}"


def test_account_names_are_bounded(env):
    """账号名有边界：长度 ≤ `ACCOUNT_NAME_MAX`、不含控制字符、**不是纯数字**（R11）。

    三条都只有"看 `--add` 的结果"才看得见（超长/换行/纯数字原来都照收，而被收下的
    纯数字名**永远无法按名字寻址**）。`--add 123` 的处置是**拒**（不是"支持数字名"），
    理由在 `appdb._account_name` 的 docstring：名字与 id 的取值空间不重叠。

    红的样子：去掉任一条校验 ⇒ 对应那一格退 0 ⇒ 红。
    """
    env.login(env.alice, env.store_a)
    for name, why in ((("a" * (appdb.ACCOUNT_NAME_MAX + 1)), "长度"),
                      ("bad\nname", "换行"),
                      ("123", "纯数字")):
        code, out, err = env.account("--add", name, "--password", "pw")
        assert code == 3, (why, name, code, out, err)
        assert "账号名" in err, (why, err)

    # 边界值本身可以建（不是"一律拒长名"）
    longest = "a" * appdb.ACCOUNT_NAME_MAX
    assert env.account("--add", longest, "--password", "pw")[0] == 0

    # `--init` 走同一个校验器：纯数字名字连库文件都不许建
    fresh = env.app_db.parent / "bounded" / "app.db"
    code, out, err = env.cli("mm-account", "--init", "123", "--password", "pw",
                             "--app-db", str(fresh))
    assert code == 3, err
    assert not fresh.exists(), "被拒的 --init 不许建库文件"


def test_removing_an_account_purges_state_and_keeps_history(env):
    """`--remove` 调的是 T-b 的 `_purge_principal`：状态全删、`audit` / `quota` 历史留。

    只在 API 层测 `_purge_principal` 不够：命令层可能"删账号"写成一条直接
    `DELETE FROM principal`——那样 `audit` 会因外键置 NULL 但没人置"主体已删"，
    而 `workspace` / `member` / `request` 会成悬空引用。这里从 CLI 那一侧钉住。
    """
    connection = env.conn()
    try:
        connection.execute(
            "INSERT INTO workspace(ws_id, name, visibility, created_at, owner, store_id) "
            "VALUES ('ws_1', 'mine', 'private', '2026-01-01T00:00:00Z', ?, 'abcd1234ef56')",
            (env.bob,))
        connection.execute(
            "INSERT INTO member(ws_id, kind, src_id, op, at_seq) "
            "VALUES ('ws_1', 'question', '9001', 'add', 1)")
        connection.execute(
            "INSERT INTO current_workspace(principal, ws_id) VALUES (?, 'ws_1')", (env.bob,))
        connection.execute(
            "INSERT INTO audit(at, who, cmd, principal_id) VALUES "
            "('2026-01-01T00:00:00Z', 'bob', 'mm-ws-add', ?)", (env.bob,))
        connection.execute(
            "INSERT INTO quota(subject, book, day, used_cmds) VALUES (?, 'cmd', "
            "'2026-01-01', 1)", (env.bob,))
        connection.commit()
    finally:
        connection.close()

    env.login(env.alice, env.store_a)
    code, out, err = env.account("--remove", "bob")
    assert code == 0, err

    connection = env.conn()
    try:
        for table, column in (("workspace", "owner"), ("current_workspace", "principal"),
                              ("request", "requested_by")):
            assert connection.execute(
                f"SELECT 1 FROM {table} WHERE {column} = ?", (env.bob,)).fetchone() is None, table
        assert connection.execute(
            "SELECT 1 FROM member WHERE ws_id = 'ws_1'").fetchone() is None
        audit = connection.execute(
            "SELECT who, principal_id, principal_deleted FROM audit").fetchone()
        assert audit is not None and audit["who"] == "bob", "audit 行不许跟着账号一起删"
        assert audit["principal_id"] is None and audit["principal_deleted"] == 1
        assert connection.execute(
            "SELECT used_cmds FROM quota WHERE subject = ?", (env.bob,)).fetchone() is not None, \
            "quota 历史账要活过账号"
    finally:
        connection.close()


def test_mm_login_and_logout_are_outside_the_gate(env):
    """两条身份命令不经过鉴权门：登录**不需要**先登录，登出在没登录时给出它自己的 3。

    红的样子：把门也挂在 `mm-login` 上 ⇒ 引导完第一个 admin 后**永远**登不进来
    （而"未登录时 mm-login 返回 3"看起来完全合理）；挂在 `mm-logout` 上 ⇒
    `session expired` 与"≥2 有效、身份不确定"这两句成了不可达。
    """
    subs = _subcommands()
    assert GATE_EXEMPT <= set(subs)
    code, out, err = env.cli("mm-login", "alice", "--store", str(env.store_a),
                             "--app-db", str(env.app_db), "--password", "pw-alice")
    assert code == 0, err                         # 没有先登录也进得来
    code, out, err = env.cli("mm-logout", "--app-db", str(env.app_db))
    assert code == 0, err
    code, out, err = env.cli("mm-logout", "--app-db", str(env.app_db))
    assert code == 3, err                         # 已经没登录了：登出自己的 3，不是门的
    assert "还没有登录" in err, err


# ---------------------------------------------------------------- T-j：权限矩阵（逐格）

#: **平台形状**的回答响应（骨架取自真实录制，只覆写取值）。这里原来造的是"键是列名"的
#: payload；平台单实体映射接上之后注册 kind 只吃平台形状（夹具形状与真实不符正是上一轮
#: 审批测试全绿、真实数据全失败的根因，见 spec 2026-11-05-sentidb-single-entity-mapping.md）。
_ANSWER_BODY = answer_detail_object(answer_id="9001", author_id="1" * 32, question_id=3001,
                                    body_text="抓回来的正文", voteup_count=3,
                                    comment_count=0, created_at=9001)
#: 平台形状的问题对象（`question` 的单实体响应；端点 403/分页，所以这条 only 由传输层 fake 喂）。
_QUESTION_BODY = {"id": "9002", "title": "抓回来的问题", "created": 9001,
                  "updated_time": 9001, "type": "question"}


def _fake_fetch(monkeypatch, body: bytes | None = None, *, payload: dict | None = None):
    """传输层 fake（与 `tests/test_corpus_cli.py` 同一个注入点：URL 拼装仍是生产代码）。"""
    blob = body if body is not None else json.dumps(
        _ANSWER_BODY if payload is None else payload, ensure_ascii=False).encode("utf-8")
    seen: list[str] = []

    def fetch(url: str) -> bytes:
        seen.append(url)
        return blob

    monkeypatch.setattr(corpus, "_http_get", fetch)
    return seen


def _create(env, name: str) -> str:
    code, out, err = env.cli("mm-workspace", "--store", str(env.store_a),
                             "--app-db", str(env.app_db), "--create", name)
    assert code == 0, (name, out, err)
    found = re.search(r"ws_[0-9a-f]{8}", out)
    assert found is not None, out
    return found.group(0)


def _run_mm(env, command: str, *argv: str):
    return env.cli(command, "--store", str(env.store_a), "--app-db", str(env.app_db), *argv)


_READ = ["mm-query", 'FIND answer FOLLOWING "someone" SIMILAR "x" TOP 10']
_WRITE_ENTITY = ["mm-ws-add", "question", "9001"]


def test_the_permission_matrix_cell_by_cell(env, monkeypatch):
    """**spec §4 的矩阵逐格**：admin 全权 / user 主区只读全见 / 用户自己的区可加移改可见性 /
    用户对别人的区仅 `shared` 可读 / 未登录全拦（除身份机制那条）。

    每一格都要有**一条可红的读数**，且**不许**用"至少一条命令被拦"代替：漏掉哪一格，那一格
    在错误实现下会静默放行。本文件其它用例各自钉过其中几格（`test_mm_account_*` /
    `test_unlogged_*`）；这条把 §4 的表按**行 × 列**走一遍，也包括最容易被漏掉的
    「**从区里移出 admin ✓**」——admin 对自己建的区照样能移出成员（"仅 owner"不等于
    "仅 user"），而对别人的区不能替她改内容。

    红的样子（举三格）：
    * 主工作区那一格：user 用 `--workspace main` 加成员 ⇒ 应 3（没有成员集），改成静默退化 ⇒ 红；
    * 别人的 `shared` 区那一格：`--list` 漏过滤 ⇒ 别人的 private 区出现（P11a）⇒ 红；
    * admin 移出那一格：把"仅 owner"写成"仅 user"⇒ admin 在自己的区移出收到 3 ⇒ 红。
    """
    # ---- ⓪ 未登录：mm-* 全拦（身份机制那三条是 D-50 的豁免，另有用例）----
    appdb.delete_session(env.app_db, env.alice)
    appdb.delete_session(env.app_db, env.bob)
    # N-09：**匿名只读白名单**先跑一遍——这 4 条未登录能跑，且不写审计。
    for command, argv in (("mm-info", []), ("mm-stats", []), ("mm-profile", []),
                          ("mm-relational", ["--kind", "answer", "--select", "src_id"])):
        code, out, err = _run_mm(env, command, *argv)
        assert code == 0, (command, out, err)

    for command, argv in (("mm-workspace", ["--list"]),
                          ("mm-query", ['FIND answer FOLLOWING "x" SIMILAR "y"']),
                          ("mm-history", ["question", "9001"]),
                          ("mm-ws-add", ["question", "9001"])):
        code, out, err = _run_mm(env, command, *argv)
        assert code == 3, (command, out, err)
        assert "登录" in err or "mm-login" in err, (command, err)

    # ---- ① user → 主工作区：**只读全见**；增/改/删语料 ✗；移出 ——（没有成员集）----
    env.login(env.bob, env.store_a)
    code, out, err = _run_mm(env, "mm-query", *_READ[1:])
    assert code == 0, ("user 读主工作区", out, err)
    for argv in (["question", "9001"], ["question", "9001", "--workspace", "main"]):
        code, out, err = _run_mm(env, "mm-ws-add", *argv)
        assert code == 3, (argv, out, err)
    for command, argv in (("mm-corpus-add", ["answer", "9001"]),
                          ("mm-corpus-update", ["answer", "9001"]),
                          ("mm-corpus-delete", ["answer", "9001", "--yes"])):
        code, out, err = _run_mm(env, command, *argv)
        assert code == 3, (command, out, err)
        assert "权限" in err, (command, err)

    # ---- ② user → **自己的区**：可加 / 可移出 / 可改可见性（含改回 private）----
    ws_own = _create(env, "bob 的区")
    assert _run_mm(env, "mm-ws-add", "question", "9001", "--workspace", ws_own)[0] == 0
    assert _run_mm(env, "mm-ws-remove", "question", "9001", "--workspace", ws_own)[0] == 0
    assert _run_mm(env, "mm-workspace", "--share", ws_own)[0] == 0
    assert _run_mm(env, "mm-workspace", "--unshare", ws_own)[0] == 0
    assert _run_mm(env, "mm-workspace", "--rename", ws_own, "bob 的区（改名）")[0] == 0

    # ---- ③ user → **别人的区**：仅 `shared` 可读；private 读不到；两者都写不了 ----
    connection = env.conn()
    try:
        carol = appdb.create_principal(connection, "carol", "pw-carol")
        connection.commit()
    finally:
        connection.close()
    ws_private = _create(env, "bob 的私有区")
    ws_shared = _create(env, "bob 的共享区")
    assert _run_mm(env, "mm-workspace", "--share", ws_shared)[0] == 0
    env.login(carol, env.store_a)
    code, out, err = _run_mm(env, "mm-workspace", "--list")
    assert code == 0, err
    assert ws_shared in out, out                              # 共享的能看见
    assert ws_private not in out, ("P11a：别人的 private 区不许出现在 --list 里", out)
    assert ws_own not in out, ("P11a：别人的 private 区（改过名那个）也不许出现", out)
    code, out, err = _run_mm(env, "mm-query", "--workspace", ws_private, *_READ[1:])
    assert code == 3 and "private" in err, (out, err)       # 拒绝 ≠ 空集
    code, out, err = _run_mm(env, "mm-query", "--workspace", ws_shared, *_READ[1:])
    assert code == 0, ("别人的 shared 区可读", out, err)     # 只读：能读
    for ws_id in (ws_private, ws_shared):
        code, out, err = _run_mm(env, "mm-ws-add", "question", "9001", "--workspace", ws_id)
        assert code == 3 and ("只有 owner" in err or "private" in err), (ws_id, out, err)
        code, out, err = _run_mm(env, "mm-ws-remove", "question", "9001", "--workspace", ws_id)
        assert code == 3, (ws_id, out, err)
    for argv in (["--share", ws_shared], ["--unshare", ws_shared],
                 ["--rename", ws_shared, "抢名字"]):
        code, out, err = _run_mm(env, "mm-workspace", *argv)
        assert code == 3 and "只有 owner" in err, (argv, out, err)

    # ---- ④ admin：读任何人的 private 区、删任何人的区；**内容只 owner 改**；能移出 ----
    env.login(env.alice, env.store_a)
    code, out, err = _run_mm(env, "mm-query", "--workspace", ws_private, *_READ[1:])
    assert code == 0, ("admin 全见：private 区也能读", out, err)
    code, out, err = _run_mm(env, "mm-workspace", "--rename", ws_own, "admin 想改")
    assert code == 3 and "只有 owner" in err, (out, err)     # 不能替别人改内容
    code, out, err = _run_mm(env, "mm-workspace", "--delete", ws_private)
    assert code == 0, ("admin 能删别人的区", out, err)

    # 「从区里移出 admin ✓」：admin **对自己建的区**照常能移出（"仅 owner"不等于"仅 user"）
    alice_ws = _create(env, "alice 的区")
    assert _run_mm(env, "mm-ws-add", "question", "9001", "--workspace", alice_ws)[0] == 0
    code, out, err = _run_mm(env, "mm-ws-remove", "question", "9001", "--workspace", alice_ws)
    assert code == 0, ("admin 能移出（matrix 那一格）", out, err)

    # 增 / 改 / 删语料：admin ✓（三条各走一次真路径，见 P1 / audit 的用例）
    _fake_fetch(monkeypatch, payload=_QUESTION_BODY)
    assert _run_mm(env, "mm-corpus-add", "question", "9002")[0] == 0
    assert _run_mm(env, "mm-corpus-update", "question", "9002")[0] == 0
    assert _run_mm(env, "mm-corpus-delete", "question", "9002", "--yes")[0] == 0

    # ---- ⑤ 引导：未登录也能跑（仅空表）——D-50 的唯一鉴权豁免 ----
    fresh = env.app_db.parent / "bootstrap" / "app.db"
    code, out, err = env.cli("mm-account", "--init", "root", "--password", "pw",
                             "--app-db", str(fresh))
    assert code == 0, err


# ---------------------------------------------------------------- T-j：mm-info（第 31 条）

# ---------------------------------------------------------------- T-j：P2（写入口计数器）

def _counting_writes(monkeypatch) -> list[str]:
    from sentidb import cli as cli_module

    calls: list[str] = []
    monkeypatch.setattr(cli_module, "_WRITE_CALLS", calls)
    return calls


def test_p2_a_user_never_reaches_any_engine_write_entry(env, monkeypatch):
    """**P2**：user 触写入口清单 ⇒ 五个写入口的**调用次数 == 0**（不是"它抛错"）。

    清单来自 `cli.WRITE_ENTRIES`（spec-3 §8 / spec §8 P2）：`put_row` / `put` / `put_edge` /
    `delete_many` / `put_many`。引擎层没有身份参数，所以唯一有效的读数是**计数器**；
    计数器挂在**唯一的库打开入口**（`_open_mm_store` → `_instrument_writes`）上。

    ⚠️ **两条读数缺一不可（R5）**：5 条语料拒绝都发生在**开库之前**（门 / 角色门更靠前）
    ⇒ 那时计数器压根没装，`calls == []` 只是"门在开库之前"的同义反复。所以同时数
    `_open_mm_store` 的调用次数：**语料拒绝 = 0 次开库**（那才是这条命令不写语料的不变量），
    `mm-ws-add` 拒绝 = **1 次开库**（store 已打开 ⇒ 那一格的 `calls == []` 才是真读数）。

    **正控制（防恒真）**：把 `_require_admin` 弄坏之后，同一个 user 用同一个 argv 必须数到
    `put` / `put_row` / `delete_many`——否则"0"可能只是"这条命令本来就不写"。
    `put_edge` / `put_many` **没有任何 CLI 命令路径**（只有装载器调它们），所以它们的
    "计数器不是摆设"用一种独立的读数钉住：对同一个包装直接调一次，必须各记一笔。
    """
    from sentidb import cli as cli_module

    calls = _counting_writes(monkeypatch)
    opened: list[str] = []
    real_open = cli_module._open_mm_store

    def counting_open(args):
        opened.append(str(getattr(args, "command", "")))
        return real_open(args)

    monkeypatch.setattr(cli_module, "_open_mm_store", counting_open)
    _fake_fetch(monkeypatch)
    env.login(env.bob, env.store_a)

    # (命令, argv, 期望的 `_open_mm_store` 调用次数)
    refusals = (("mm-corpus-add", ["answer", "9001"], 0),
                ("mm-corpus-add", ["user", "a" * 32], 0),
                ("mm-corpus-update", ["answer", "9001"], 0),
                ("mm-corpus-delete", ["answer", "9001", "--yes"], 0),
                ("mm-corpus-delete", ["user", "a" * 32, "--yes"], 0),
                ("mm-ws-add", ["answer", "9001"], 1))
    for command, argv, expected_opens in refusals:
        opened.clear()
        code, out, err = _run_mm(env, command, *argv)
        assert code == 3, (command, argv, out, err)
        assert calls == [], f"被拒的 {command} 走到了写入口：{calls}"
        assert len(opened) == expected_opens, (
            f"被拒的 {command} 的开库次数应为 {expected_opens}，实际 {opened}："
            "语料拒绝必须连 store 都不打开；mm-ws-add 的拒绝发生在开库之后")

    # 正控制：角色门坏掉时，同一个 user 的同一批 argv 必须数到写入口
    monkeypatch.setattr(cli_module, "_require_admin", lambda *a, **k: "sabotage")
    _run_mm(env, "mm-corpus-add", "answer", "9001")
    assert "put" in calls, ("正控制失败：corpus-add 没走到 put", calls)
    calls.clear()
    # user 那一格要换一份**平台形状**的用户响应：身份闸要求 `id` 与 key 相同
    # （`"a" * 32`），而默认夹具是 answer。
    _fake_fetch(monkeypatch, payload=user_profile_object(
        user_id="a" * 32, url_token="someone", name="someone", headline="",
        follower_count=0))
    _run_mm(env, "mm-corpus-add", "user", "a" * 32)
    assert "put_row" in calls, ("正控制失败：user 的 add 没走到 put_row", calls)
    calls.clear()
    _run_mm(env, "mm-corpus-delete", "question", "9002", "--yes")
    assert "delete_many" in calls, ("正控制失败：delete 没走到 delete_many", calls)

    # 另外两条写入口没有命令路径：计数器对它们照样会记（否则"0"是恒真）
    calls.clear()
    store = mm.MultiModelStore(str(env.store_a))
    try:
        cli_module._instrument_writes(store)
        store.put_edge("follow", "a" * 32, "b" * 32)
        store.put_many([])
    finally:
        store.close()
    assert calls == ["put_edge", "put_many"], calls


# ---------------------------------------------------------------- T-j：audit 写点

def test_audit_who_comes_from_the_session_and_all_nine_columns_are_filled(env, monkeypatch):
    """**audit 的写点（T-j）**：`who` 来自 session（快照名）+ `principal_id`；九列全填。

    spec-3 §7.2 的九列是 `at / who / cmd / target_kind / target_src_id / seq /
    affected_rows / note`（+ `id`），D-45 又加了 `principal_id` 与"主体已删"。
    命令层写的是**可信的一半**：`who` = 会话 principal 的 `name` 快照（`alice`），
    **不是**自报的 `observed_by`（那个只允许出现在 `note` 里，标 `self_declared`）。
    红的样子：`who` 取自自报串（喂一个和会话不同的值 ⇒ 断言红）；`principal_id` 留 NULL
    （"删账号保 audit"那一半就没了）；`seq` 记成提交前 / NULL；`affected_rows` 恒 1
    （幂等未命中也记 1）；只给三条语料命令中的一条写审计（少一行 ⇒ 行数断言红）。
    """
    _fake_fetch(monkeypatch, payload=_QUESTION_BODY)
    env.login(env.alice, env.store_a)
    assert _run_mm(env, "mm-corpus-add", "question", "9002")[0] == 0
    assert _run_mm(env, "mm-corpus-update", "question", "9002")[0] == 0
    assert _run_mm(env, "mm-corpus-delete", "question", "9002", "--yes")[0] == 0

    # 另外三条写点（成员 / 工作区 / 可见性）也各留一行：报告里列的清单要和这里一致
    ws_id = _create(env, "audit 的区")
    assert _run_mm(env, "mm-ws-add", "question", "9001", "--workspace", ws_id)[0] == 0
    assert _run_mm(env, "mm-workspace", "--share", ws_id)[0] == 0

    conn = env.conn()
    try:
        columns = ", ".join(("id",) + appdb.AUDIT_COLUMNS + ("principal_id",))
        rows = [dict(row) for row in conn.execute(
            f"SELECT {columns} FROM audit ORDER BY id")]
    finally:
        conn.close()

    commands = [row["cmd"] for row in rows]
    assert commands == ["mm-corpus-add", "mm-corpus-update", "mm-corpus-delete",
                        "mm-workspace --create", "mm-ws-add", "mm-workspace --share"], commands
    from datetime import datetime

    for row in rows:
        assert row["who"] == "alice", row                 # 会话快照名，不是自报值
        assert row["principal_id"] == env.alice, row      # 可信的那一半
        assert re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?\+00:00", row["at"]), row
        assert datetime.fromisoformat(row["at"]).utcoffset() is not None, row["at"]
        assert row["note"], row
    corpus_rows = rows[:3]
    assert [row["target_kind"] for row in corpus_rows] == ["question"] * 3
    assert [row["target_src_id"] for row in corpus_rows] == ["9002"] * 3
    assert [row["seq"] for row in corpus_rows] == [3, 4, 5], corpus_rows
    assert [row["affected_rows"] for row in corpus_rows] == [1, 1, 1], corpus_rows
    assert "self_declared" in rows[0]["note"], rows[0]["note"]
    # 只在 `app.db` 上动的命令：`target_kind/src_id` 与 `seq` 按动作给（工作区本身不是实体，
    # `--create` / `--share` 没有语料提交 ⇒ 那两列与 seq 都是 NULL；`mm-ws-add` 的目标是
    # 实体 question/9001，seq 是当时的 head=5）
    workspace_rows = rows[3:]
    assert [row["target_kind"] for row in workspace_rows] == [None, "question", None], workspace_rows
    assert [row["target_src_id"] for row in workspace_rows] == [None, "9001", None], workspace_rows
    assert [row["seq"] for row in workspace_rows] == [None, 5, None], workspace_rows

    # 幂等未命中要记 0（不是"命令跑过"就记 1）
    _run_mm(env, "mm-corpus-delete", "question", "9002", "--yes")
    conn = env.conn()
    try:
        idle = conn.execute(
            "SELECT affected_rows FROM audit ORDER BY id DESC LIMIT 1").fetchone()[0]
    finally:
        conn.close()
    assert idle == 0, idle

    # **R7 口径统一**：成员命令的幂等未命中**也留一行**（affected_rows=0），
    # 与 `--share` / 流程 B / `mm-corpus-delete` 一致：审计记"操作发生了"。
    assert _run_mm(env, "mm-ws-add", "question", "9001", "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        last = conn.execute(
            "SELECT cmd, affected_rows, seq FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    assert (last["cmd"], last["affected_rows"], last["seq"]) == ("mm-ws-add", 0, 5), dict(last)

    # **守卫自己的判据（R12）**：每条守卫都 pin 到**具体文案**，不是裸 `ValueError`
    # （`record_audit` 自己能抛 4 种；裸 raises 不证明"是这条守卫"）。
    from sentidb import cli as cli_module

    cases = (
        (dict(who="  ", cmd="mm-x"), "audit.who"),
        (dict(who="bad\nname", cmd="mm-x"), "控制字符"),
        (dict(who="a" * (appdb.AUDIT_WHO_MAX + 1), cmd="mm-x"), "太长"),
        (dict(who="alice", cmd="bad\ncmd"), "audit.cmd"),
        (dict(who="alice", cmd="mm-x", note="x" * (appdb.AUDIT_NOTE_MAX + 1)),
         "audit.note"),
        (dict(who="alice", cmd="mm-x", affected_rows=-1), "affected_rows"),
        (dict(who="alice", cmd="mm-x", seq=True), "audit.seq"),
    )
    conn = env.conn()
    try:
        for kwargs, pattern in cases:
            with pytest.raises(ValueError, match=pattern):
                appdb.record_audit(conn, principal_id=env.alice, **kwargs)
        conn.rollback()
    finally:
        conn.close()

    # 另一半：会话主体在 principal 表里不存在时，`_audit` 拒绝编一个 who。
    class _Gone:
        principal_id = 999

    conn = env.conn()
    try:
        with pytest.raises(ValueError, match="在 principal 表里不存在"):
            cli_module._audit(conn, _Gone(), "mm-x")
        conn.rollback()
    finally:
        conn.close()

# ---------------------------------------------------------------- 复审 R1/R3/R4/R9

def test_r1_an_admin_can_remove_their_own_account_and_the_audit_keeps_the_snapshot(env):
    """**R1**：自删账号 ⇒ **0**、账号没了、audit 有一行（who 是快照名、principal_id=NULL）、
    无 Traceback。

    红的样子（修之前）：`_purge_principal` 先提交并删掉执行者 ⇒ 事后取 `who` 得到 None
    ⇒ `ValueError` ⇒ **1**，而账号已经删了、审计一行都没有（三样全错）。
    修法是"**purge 之前取执行者快照、purge 之后用快照写审计**"。`principal_id` 只能给
    NULL：执行者已不在表里，写悬空 id 会被 `PRAGMA foreign_keys=ON` 拒绝。
    """
    connection = env.conn()
    try:
        appdb.create_principal(connection, "dave", "pw-dave", role="admin")
        connection.commit()
        dave = int(connection.execute(
            "SELECT id FROM principal WHERE name = 'dave'").fetchone()[0])
    finally:
        connection.close()
    env.login(dave, env.store_a)
    code, out, err = env.account("--remove", "dave")
    assert code == 0, (out, err)
    assert "Traceback" not in err, err
    conn = env.conn()
    try:
        assert conn.execute(
            "SELECT 1 FROM principal WHERE name = 'dave'").fetchone() is None, "账号应已删除"
        row = conn.execute(
            "SELECT who, principal_id, note FROM audit WHERE cmd = 'mm-account --remove'"
        ).fetchone()
        assert row is not None, "自删也要留一条审计"
        assert row["who"] == "dave", row              # 快照名（账号已不在表里）
        assert row["principal_id"] is None, row       # FK：不能写已删 id
        assert "执行者即被删账号" in row["note"], row
    finally:
        conn.close()
    # 账号没了 ⇒ 身份也没了：任何 mm-* 都回到"先登录"
    code, out, err = env.account("--list")
    assert code == 3, (code, out, err)


def test_r3_mm_info_does_not_lazy_create_row_segments_on_an_empty_store(env, tmp_path):
    """**R3**：`mm-info` 在空库上**一个新文件都不建**（尤其不许懒建 0 字节 `<kind>.rows`）。

    红的样子：用 `all_rows()`/`rows_in()` 数活行 ⇒ `_rows_of()` 是 `create=not exists`
    ⇒ 第一次 `mm-info` 就写出 6 个空段文件（修之前实测 5 个；装载器 schema 是 6 个）。
    修法：`MultiModelStore.live_rows()` 走 `_row_segment_for_visibility`（`create=False`）。
    """
    empty = tmp_path / "empty-store"
    store = loader.create_multimodel_store(empty, embedding=HashingEmbedding(dim=4))
    store.close()
    before = {item.name for item in empty.iterdir()}
    assert not list(empty.glob("*.rows")), before
    env.login(env.alice, empty)
    code, out, err = env.cli("mm-info", "--store", str(empty), "--app-db", str(env.app_db))
    assert code == 0, (out, err)
    after = {item.name for item in empty.iterdir()}
    assert after - before <= {"LOCK"}, f"mm-info 新建了文件：{sorted(after - before)}"
    assert not list(empty.glob("*.rows")), f"懒建了空行段：{list(empty.glob('*.rows'))}"
    for kind in ("user", "question", "answer", "article", "pin", "comment"):
        assert f"活行 {kind}：0" in out, out


def test_r4_flow_b_audit_failure_rolls_back_the_request_and_the_quota(env, monkeypatch):
    """**R4**：`_request_flow_b` 的审计与"申请行 + 配额"**同一事务**：`_audit` 抛 ⇒ 两样都不落。

    红的样子（修之前）：`create_request` 之后先 `conn.commit()` 再 `_audit` ⇒ `_audit` 抛时
    申请与配额**已经落库**，而审计没落（"申请落了、审计没落"的半完成）。
    """
    from sentidb import cli as cli_module

    env.login(env.bob, env.store_a)
    ws_id = _create(env, "流程 B 的区")

    def boom(*args, **kwargs):
        raise ValueError("audit boom")

    monkeypatch.setattr(cli_module, "_audit", boom)
    code, out, err = _run_mm(env, "mm-ws-add", "answer", "9999", "--workspace", ws_id)
    assert code == 1, (out, err)
    assert "audit boom" in err, err
    conn = env.conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 0, (
            "审计失败时 request 不许留下")
        assert conn.execute(
            "SELECT COALESCE(SUM(used_cmds), 0) FROM quota").fetchone()[0] == 0, (
            "审计失败时配额账不许留下")
    finally:
        conn.close()


def test_r9_approve_writes_an_audit_row_that_survives_the_applicant(env, monkeypatch):
    """**R9**：`mm-request --approve` 必须写 audit（唯一"admin 替别人造语料"的动作）。

    申请人账号被删时 `request` 行会一并删除（spec §2），`audit` 是唯一保留 `who` 快照的
    表 ⇒ 不记这一行，"这批语料是谁造的"就只剩语料本身、没有可信记录。
    断言：`cmd` / `seq == request.seq` / `target_kind`+`target_src_id` / `affected_rows` /
    `who`=执行者 admin / note 带 request id 与申请人；**删掉申请人之后那一行仍在**。
    """
    _fake_fetch(monkeypatch)
    env.login(env.bob, env.store_a)
    ws_id = _create(env, "R9 的区")
    # 主库没有 answer/9001 ⇒ 流程 B：写 pending 申请
    assert _run_mm(env, "mm-ws-add", "answer", "9001", "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        rid = int(conn.execute(
            "SELECT id FROM request WHERE requested_by = ? AND state = 'pending'",
            (env.bob,)).fetchone()[0])
    finally:
        conn.close()

    env.login(env.alice, env.store_a)
    code, out, err = _run_mm(env, "mm-request", "--approve", str(rid))
    assert code == 0, (out, err)
    conn = env.conn()
    try:
        request_seq = conn.execute("SELECT seq FROM request WHERE id = ?", (rid,)).fetchone()[0]
        assert request_seq is not None
        row = conn.execute(
            "SELECT who, cmd, target_kind, target_src_id, seq, affected_rows, note "
            "FROM audit WHERE cmd = 'mm-request --approve'").fetchone()
    finally:
        conn.close()
    assert row is not None, "approve 没有写 audit（申请人被删后就丢了 provenance）"
    assert row["who"] == "alice", row                  # 执行者 admin 的会话快照
    assert row["seq"] == request_seq > 0, dict(row)    # 与 request.seq 一致
    assert (row["target_kind"], row["target_src_id"]) == ("answer", "9001"), dict(row)
    assert row["affected_rows"] == 1, dict(row)        # 成员行
    assert f"request_id={rid}" in row["note"] and "bob" in row["note"], row["note"]

    # 删掉申请人：request 行没了，audit 行仍在（who 快照 + note 里的申请人名）
    code, out, err = env.account("--remove", "bob")
    assert code == 0, (out, err)
    conn = env.conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 0
        kept = conn.execute(
            "SELECT who, note FROM audit WHERE cmd = 'mm-request --approve'").fetchone()
        assert kept is not None and kept["who"] == "alice", kept
        assert "bob" in kept["note"], kept
    finally:
        conn.close()


# ---------------------------------------------------------------- 复审 R15：approve 的失败分支

def test_r15_a_failure_after_the_corpus_commit_still_writes_audit(env, monkeypatch):
    """**R15①②**：语料已提交、join 失败 ⇒ audit 有一行（affected_rows=0、note 含"语料提交之后"）；
    删掉申请人之后那行仍在；`state=failed`、无成员行。

    红的样子（修之前）：失败分支只把 `request` 置 failed、不写 audit ⇒ 申请人一删
    （`request` 行随账号删除）那批已经入库的语料就没有任何 provenance。
    """
    _fake_fetch(monkeypatch)
    env.login(env.bob, env.store_a)
    ws_id = _create(env, "R15 的区")
    # 主库无 answer/9001 ⇒ 流程 B：pending 申请
    assert _run_mm(env, "mm-ws-add", "answer", "9001", "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        rid = int(conn.execute(
            "SELECT id FROM request WHERE requested_by = ?", (env.bob,)).fetchone()[0])
    finally:
        conn.close()

    env.login(env.alice, env.store_a)
    # 让"写成员行"失败（这一格在语料提交之后）
    def boom(*args, **kwargs):
        raise appdb.UsageError("成员写失败（R15 夹具）")

    original_set_member = appdb.set_member
    monkeypatch.setattr(appdb, "set_member", boom)
    code, out, err = _run_mm(env, "mm-request", "--approve", str(rid))
    assert code == 1, (out, err)

    conn = env.conn()
    try:
        request_row = conn.execute(
            "SELECT state, seq FROM request WHERE id = ?", (rid,)).fetchone()
        assert request_row["seq"] is not None, "夹具前提：语料必须已提交（seq 非 NULL）"
        assert request_row["state"] == "failed", dict(request_row)
        assert conn.execute(
            "SELECT COUNT(*) FROM member WHERE ws_id = ?", (ws_id,)).fetchone()[0] == 0, (
            "失败时成员行不许落")
        row = conn.execute(
            "SELECT who, cmd, seq, affected_rows, note FROM audit "
            "WHERE cmd = 'mm-request --approve'").fetchone()
    finally:
        conn.close()
    assert row is not None, "语料提交之后的失败没有审计（申请人被删就丢了 provenance）"
    assert row["who"] == "alice", dict(row)
    assert row["seq"] == request_row["seq"], dict(row)
    assert row["affected_rows"] == 0, dict(row)
    assert "语料提交之后" in row["note"] and f"request_id={rid}" in row["note"], row["note"]

    # ② 删掉申请人：request 行没了，audit 行仍在、who 快照保留
    monkeypatch.setattr(appdb, "set_member", original_set_member)
    code, out, err = env.account("--remove", "bob")
    assert code == 0, (out, err)
    conn = env.conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 0
        kept = conn.execute(
            "SELECT who, note FROM audit WHERE cmd = 'mm-request --approve'").fetchone()
        assert kept is not None and kept["who"] == "alice", kept
        assert "bob" in kept["note"], kept
    finally:
        conn.close()


def test_r15_a_fetch_failure_before_the_commit_writes_no_audit(env, monkeypatch):
    """**R15③**：抓取就失败（`request.seq` 仍 NULL）⇒ **audit 不增行**。

    这一格没有"造出语料"，只是状态迁移（与 `--reject` 同类）——写成"任何失败都写"
    就是错的。夹具：注入抛错的传输层，让 approve 在 ingest 之前失败。
    """
    env.login(env.bob, env.store_a)
    ws_id = _create(env, "R15 抓取失败的区")
    assert _run_mm(env, "mm-ws-add", "answer", "9001", "--workspace", ws_id)[0] == 0
    conn = env.conn()
    try:
        rid = int(conn.execute(
            "SELECT id FROM request WHERE requested_by = ?", (env.bob,)).fetchone()[0])
    finally:
        conn.close()

    def boom(url):
        raise RuntimeError("网络不通（R15 夹具）")

    monkeypatch.setattr(corpus, "_http_get", boom)
    env.login(env.alice, env.store_a)
    code, out, err = _run_mm(env, "mm-request", "--approve", str(rid))
    assert code == 1, (out, err)
    conn = env.conn()
    try:
        request_row = conn.execute(
            "SELECT state, seq FROM request WHERE id = ?", (rid,)).fetchone()
        assert request_row["state"] == "failed", dict(request_row)
        assert request_row["seq"] is None, "抓取就失败时 seq 必须仍为 NULL"
        # T-21 改了这条口径：抓取就失败**也要留痕**（`outcome='failed'`、`seq IS NULL`），
        # 但**不许冒充提交级审计** —— 判据从"一行都不写"变成"写的那一行没有提交号"。
        rows = [dict(row) for row in conn.execute(
            "SELECT seq, affected_rows, outcome, note FROM audit "
            "WHERE cmd = 'mm-request --approve'")]
        assert len(rows) == 1, rows
        assert rows[0]["seq"] is None and rows[0]["affected_rows"] == 0, rows[0]
        assert rows[0]["outcome"] == "failed", rows[0]
        assert "网络不通" in (rows[0]["note"] or ""), rows[0]
    finally:
        conn.close()
