"""`mm-ui` 的**唯一写动作**：把一次取数交付成三件套。

## 为什么这一层必须存在

研究台原来**一条写接口都没有**（`do_GET` 全只读、`do_POST` 只有登录/工作区/管理三条，
它们都不落文件）。于是「导出」按钮只能做两件事之一：

* 把两条命令拼成文本让用户自己去命令行跑（`xio.js` 的「复制命令」，诚实）；
* 或者打一句「已导出 N 条 · 演示未落文件」（**假的**：什么都没落）。

后一种正是本项目最不能容忍的东西 —— 把做不了的事渲染成做完了。2026-11-19 的裁决是
**真做**：开一条写端点，但把它关得足够小。

## 这条写端点的边界（写在这里，也写在 `docs/11-前端.md`）

1. **只写一个地方**：`<store 的父目录>/exports/`（下面 `default_dir()`）。不写库、不写
   `app.db`、不写仓库里的任何文件。换句话说：**它不能让库变样**。
2. **只走 CLI**：这一层只拼 argv 调 `cli.main`，不自己算一行数据。所以配额、登录门、
   `--max-bytes`、`--columns` 的校验、manifest 的 sha256 全部是**命令面那一份**。
3. **两种来源，都表达"我看到的东西"**：
   * `kinds` + `where` + `limit`：这次查询匹配的那些行 —— 先
     `mm-relational … --into` 落制品，再 `mm-export … --from` 交付；
   * `ids`：屏幕上这一页的那些行（`kind/src_id` 名单）—— 走 `mm-export --from-ids`。
4. **失败就说失败**：`mm-export` 的 rc 原样回来（3 参数错 / 4 结构缺口 / 5 版本不认识），
   外加它自己那句人话。前端据此显示，不许兜成"成功"。

## 为什么"先落制品再导"而不是直接 `--kind`

`mm-export` 的四种来源里**没有 `--where`**：它要么整表（`--kind`）、要么一份名单
（`--from-ids`）、要么一条语句（`--from-query`）、要么一份制品（`--from`）。
而界面上的"导出"语义是**「导出我这次查到的」**（带筛选、带 limit），所以先让
`mm-relational --into` 把这次结果落成制品，再让 `mm-export --from` 读它 ——
这也是「结果即制品」那条设计在界面上的自然用法。
"""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

#: 导出目录名（相对 `<store 的父目录>`）。**只写这里**，见模块 docstring 第 1 条。
EXPORT_DIRNAME = "exports"

#: 制品的固定名字。用固定名而不是时间戳，是为了让 `<store>/.results/` 不随点导出次数长大；
#: 反正导出完就不需要它了（数据已经落进 exports/）。
ARTIFACT_NAME = "ui-export"


def store_of(base: list[str]) -> str | None:
    """从 CLI 的公共参数里取 `--store`（`base` 就是 `["--store", …, "--app-db", …]`）。"""
    for index, token in enumerate(base):
        if token == "--store" and index + 1 < len(base):
            return base[index + 1]
    return None


def default_dir(store: str | None) -> Path | None:
    """`<store 的父目录>/exports`。拿不到 store 路径 ⇒ `None`（调用方据此拒绝）。"""
    if not store:
        return None
    return Path(store).expanduser().resolve().parent / EXPORT_DIRNAME


def _tree(root: Path) -> list[dict]:
    """列出产物目录里这一次写下的文件（按名字排序，带字节数与 sha256）。"""
    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        data = path.read_bytes()
        files.append({
            "name": str(path.relative_to(root)).replace("\\", "/"),
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    return files


def _manifest(root: Path) -> dict | None:
    """读整包那份 manifest（出处）。它叫什么都由 `mm-export` 定，这里按后缀找。

    找不到不是错误：`--bundle data` 刻意**不给**变量字典与出处（N-06），
    那种导出「不是一件可交付物」。所以返回 `None` 而调用方要说清这一点。
    """
    for path in sorted(root.rglob("*.manifest.json")):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def _produced_before(root: Path) -> set[str]:
    """导出前目录里已有什么（用于只把**这一次新增/覆盖**的文件报给前端）。"""
    if not root.is_dir():
        return set()
    return {str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file()}


def export(run, base: list[str], *, kinds: list[str] | None = None,
           where: str | None = None, limit: int | None = None,
           ids: list[str] | None = None, workspace: str | None = None,
           bundle: str = "full", fmt: str = "csv",
           out_dir: str | None = None, force: bool = True) -> dict:
    """跑一次真导出，返回**可以原样交给前端**的结构。

    `run` 是 `sentidb.ui.server.run` 的适配器（`(argv, fresh=False) -> (code, out, err)`）；
    传进来而不是 import，是为了不让这一层依赖 HTTP 壳（也让测试能换成记录 argv 的桩）。
    """
    store = store_of(base)
    target = Path(out_dir).expanduser() if out_dir else default_dir(store)
    if target is None:
        return {"ok": False, "code": 3, "dir": None,
                "error": "这一屏的载荷里没有库路径（store），拼不出一条跑得通的导出命令"}
    target = target.resolve()
    before = _produced_before(target)
    target.mkdir(parents=True, exist_ok=True)
    steps: list[list[str]] = []
    texts: list[str] = []

    if ids:
        handle = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                             encoding="utf-8", newline="\n")
        try:
            handle.write("\n".join(str(one) for one in ids) + "\n")
            handle.close()
            argv = ["mm-export", *base, "--out", str(target), "--from-ids", handle.name,
                    "--format", fmt, "--bundle", bundle]
        finally:
            pass
        if force:
            argv.append("--force")
        steps.append(argv)
        code, out, err = run(argv)
        texts.append(out + err)
        Path(handle.name).unlink(missing_ok=True)
    elif kinds:
        # 第一步：这次查询匹配的行落成制品（`--into`）
        first = ["mm-relational", *base, "--kind", *kinds, "--into", ARTIFACT_NAME]
        if where:
            first += ["--where", where]
        if limit:
            first += ["--limit", str(limit)]
        if workspace:
            first += ["--workspace", workspace]
        first.append("--force")
        steps.append(first)
        code, out, err = run(first)
        texts.append(out + err)
        if code != 0:
            return _fail(code, out + err, target, before, steps)
        # 第二步：把制品交付成三件套
        second = ["mm-export", *base, "--out", str(target), "--from", ARTIFACT_NAME,
                  "--format", fmt, "--bundle", bundle]
        if force:
            second.append("--force")
        steps.append(second)
        code, out, err = run(second)
        texts.append(out + err)
    else:
        return {"ok": False, "code": 3, "dir": str(target),
                "error": "导出要说清导什么：给 kind（这次查询的类别）或 ids（这一页的行）"}

    if code != 0:
        return _fail(code, texts[-1], target, before, steps)

    files = [one for one in _tree(target) if one["name"] not in before]
    if not files:                        # `--force` 覆盖同名文件时"新增"集合是空的
        files = _tree(target)
    return {
        "ok": True,
        "code": 0,
        "dir": str(target),
        "files": files,
        "manifest": _manifest(target),
        "bundle": bundle,
        "format": fmt,
        "steps": [" ".join(one) for one in steps],
        "text": texts[-1],
    }


def _fail(code: int, text: str, target: Path, before: set[str],
          steps: list[list[str]]) -> dict:
    """失败也要把"试过什么命令"交回去 —— 否则用户只知道失败、不知道失败在哪一步。"""
    return {
        "ok": False,
        "code": int(code),
        "dir": str(target),
        "files": [one for one in _tree(target) if one["name"] not in before]
        if target.is_dir() else [],
        "error": (text or "").strip() or f"导出失败（退出码 {code}）",
        "steps": [" ".join(one) for one in steps],
    }


#: 前端可以要的两种交付形态（与 `mm-export --bundle` 一一对应）。
BUNDLES = {"full": "三件套（数据 + 变量字典 + 出处）", "data": "只有数据（不是可交付物）"}
#: 前端可以要的两种数据文件形态。
FORMATS = {"csv": "CSV（带 BOM，Excel 打开中文不乱码）", "jsonl": "JSONL（null/缺键/空串分得开）"}


