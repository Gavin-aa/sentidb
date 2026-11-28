"""派生快照缓存：`mm-profile` / `mm-stats` 的输出按库状态 + 参数 + 代码存成小文件。

这两条命令的输出是**库状态的函数**：同一个提交点 + 同一批参数 ⇒ 同一份输出。冷跑的
成本是把 158 MB 行段解成 21 万个 dict、在纯 Python 里过 710 万个值（实测 6.4 s /
5.9 s），而那份输出只有几百 KB。

存放在 `tempfile.gettempdir()/sentidb-derived/`，**绝不写进库目录**：库目录里多一个
文件会牵动 `_tracked_names()` / `_recover()` 的孤儿尾巴 / `mm-snapshot` / `mm-export`
/ `verify()`，那是完全不必要的风险。

键（任何一格不同就 miss）：格式版本号 + `store_id` + `head` + 每个已提交投影文件的
`(名字, 长度)` 有序摘要 + 参数表的去重有序串（`vars(args)`：键排序、跳过可调用对象）+
代码摘要（`src/sentidb/**/*.py` 内容 sha256）。

红线：读不出来 / 解析失败 / 键对不上 / 文件被截断 ⇒ 返回 `None`，调用方悄悄重算；
本模块**绝不抛异常、绝不返回旧数**。只有 `rc == 0` 才由调用方落盘，所以命中时的 rc
恒为 0（`save` 仍把 rc 记进文件；读到非 0 一律当 miss）。

两个关闭开关：`SENTIDB_NO_DERIVED_CACHE` 非空 ⇒ 整个缓存关闭（读也不读、写也不写）；
`PYTEST_CURRENT_TEST` 存在 ⇒ 同样关闭。**理由**：测试会 monkeypatch 内部实现，而代码
摘要看不见 monkeypatch ⇒ 缓存会把「改坏了」掩盖成「和上次一样」。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

FORMAT_VERSION = 1
CACHE_DIRNAME = "sentidb-derived"
DISABLE_ENV = "SENTIDB_NO_DERIVED_CACHE"
PYTEST_ENV = "PYTEST_CURRENT_TEST"
_CODE_DIGEST: str | None = None


def _disabled() -> bool:
    """缓存是否整体关闭（两个环境变量，任一命中）。"""
    return bool(os.environ.get(DISABLE_ENV)) or PYTEST_ENV in os.environ


def _code_digest() -> str:
    """`src/sentidb/**/*.py` 全部内容（含相对路径）的 sha256；一个进程只算一次。"""
    global _CODE_DIGEST
    if _CODE_DIGEST is None:
        root = Path(__file__).resolve().parent
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*.py")):
            digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\x00")
            digest.update(path.read_bytes() + b"\x00")
        _CODE_DIGEST = digest.hexdigest()
    return _CODE_DIGEST


def _argv_text(argv) -> str:
    """参数表 → 去重有序串（`dict` 按键排序并跳过可调用对象）。"""
    if isinstance(argv, str):
        return argv
    if isinstance(argv, dict):
        items = sorted((str(key), value) for key, value in argv.items())
        return "\x1f".join(f"{key}={value!r}" for key, value in items
                           if not callable(value))
    return "\x1f".join(sorted({str(item) for item in argv}))


def _key(store, namespace: str, argv) -> str:
    """当前库状态 + 参数 + 代码的摘要（任何一格不同 ⇒ 不同的键）。"""
    from sentidb import appdb

    point = store.commit_point
    lengths = json.dumps(sorted((str(name), int(size))
                                for name, size in point["lengths"].items()),
                         ensure_ascii=False, separators=(",", ":"))
    body = "\n".join((f"format={FORMAT_VERSION}", f"namespace={namespace}",
                      f"store_id={appdb.store_id(store.path)}",
                      f"head={int(point['head'])}", f"lengths={lengths}",
                      f"argv={_argv_text(argv)}", f"code={_code_digest()}"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _path(namespace: str, key: str) -> Path:
    return Path(tempfile.gettempdir()) / CACHE_DIRNAME / f"{namespace}-{key}.json"


def _lengths_match(store, point) -> bool:
    """`commit.json` 里记的每个投影长度，与盘上**现在**的大小逐一对得上吗。

    为什么命中路径也要查这一格：缓存键用的是 `commit.json` 的 `head` + `lengths`，
    而**外部把某个投影文件截短**并不会改 `commit.json` ⇒ 键照样命中，于是"文件被截短了"
    会被缓存掩盖成"一切正常"。这里用 `os.stat` 把那份长度对一遍（大库 7 个文件，约 1 ms），
    对不上就返回 `False` ⇒ 调用方悄悄重算（重算会照旧报 `Corrupt`，判据一个字不丢）。

    `lengths` 里记 0 而文件不存在，算对得上（"这个投影还没有内容"是合法状态）。
    """
    try:
        for name, size in point["lengths"].items():
            path = Path(store.path) / str(name)
            try:
                actual = path.stat().st_size
            except FileNotFoundError:
                if int(size) != 0:
                    return False
                continue
            if actual != int(size):
                return False
    except Exception:
        return False
    return True


def load(store, namespace: str, argv) -> str | None:
    """命中 ⇒ 返回缓存的文本；任何异常/不一致 ⇒ `None`（调用方重算）。"""
    if _disabled():
        return None
    try:
        key = _key(store, namespace, argv)
        payload = json.loads(_path(namespace, key).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("key") != key:
            return None
        text, rc = payload.get("text"), payload.get("rc")
        if not isinstance(text, str) or not isinstance(rc, int) or rc != 0:
            return None
        # 盘上的字节必须与键里那份提交点对得上（外部截短 ⇒ 宁可重算，绝不给旧数）
        if not _lengths_match(store, store.commit_point):
            return None
        return text
    except Exception:                       # 红线：读不出来就静默重算
        return None


def save(store, namespace: str, argv, text: str, rc: int) -> None:
    """`rc == 0` 时落盘（原子写）；任何异常都吞掉——缓存坏了不该影响命令。"""
    if _disabled() or rc != 0:
        return
    try:
        key = _key(store, namespace, argv)
        target = _path(namespace, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"key": key, "text": text, "rc": int(rc)},
                          ensure_ascii=False)
        handle, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-",
                                       suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(body)
        os.replace(tmp, target)
    except Exception:                       # 红线：写不进去也不影响命令
        return


def load_value(store, namespace: str, argv):
    """取一个**非文本**的派生值（例如一个布尔判定）；没有/坏了 ⇒ `None`。

    与 `load()` 同一套键与红线，只差载荷形状（`{"key", "value"}` 而不是
    `{"key", "text", "rc"}`）。给"算一次很贵、但结果很小"的判据用——
    例如 `cli._relational_default_order()` 那个"索引序 == 默认序吗"的结论。
    """
    if _disabled():
        return None
    try:
        key = _key(store, namespace, argv)
        payload = json.loads(_path(namespace, key).read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("key") != key:
            return None
        if "value" not in payload:
            return None
        if not _lengths_match(store, store.commit_point):
            return None
        return payload["value"]
    except Exception:                       # 红线：读不出来就静默重算
        return None


def save_value(store, namespace: str, argv, value) -> None:
    """落一个**非文本**的派生值（必须是 JSON 可序列化的：`bool` / 数字 / 小 list）。"""
    if _disabled():
        return
    try:
        key = _key(store, namespace, argv)
        target = _path(namespace, key)
        target.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"key": key, "value": value}, ensure_ascii=False)
        handle, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-",
                                       suffix=".json")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(body)
        os.replace(tmp, target)
    except Exception:                       # 红线：写不进去也不影响命令
        return
