"""事件实体化（D-05 v1）：**签字、版本、撤回、未签候选**。

## 四条形状（写死在这里，实现与判据都照它）

1. **一个事件 = 一份冻结的成员名单**：`<store>/.results/evt-E-001.jsonl`（`origin="keys"`，
   一行一个成员键）。名单一旦写出**永不改写**——"冻结"就是这一句。
2. **号与摘要解耦**：`E-001` 给人（每库自增、稳定、能写进论文），`candidate_id`（成员键集
   摘要，`events._event_id` 算的那个）给机器。两者的关系记在事件记录里，**不互相顶替**。
3. **版本 = 另一份制品**：`evt-E-001.v2`。事件可以修订，但**每一版都冻结**；
   修订不改 v1 的文件。
4. **撤回 = 标记 `withdrawn`，不物理删**：删掉的话，"我曾确认过这个事件"这段研究过程就没了，
   而它和"这个事件不存在"是两件事。撤回之后 `--event` 拒（3，说明已撤回），
   `mm-event-list` 仍列出它并标注撤回时间/人。

## 索引是派生物

`<store>/.events/index.json` 只是"事件号 → 名字/最新版本"的**缓存**；真相是
事件记录文件（`:start` 之后每事件一份）。`mm-event-list --rebuild` 扫记录重建索引 ⇒
不存在两份互相矛盾的真相。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

EVENTS_DIRNAME = ".events"
INDEX_NAME = "index.json"
ARTIFACT_PREFIX = "evt-"
#: 未签字候选的扫描范围：`mm-events` 写出的制品（`origin="rows"` + 合成列 `event_id`）。
CANDIDATE_COMMAND = "mm-events"


class EventError(ValueError):
    """事件层的拒绝（调用方映射成 3 或 1）。"""


# ---------------------------------------------------------------- 路径


def events_dir(store) -> Path:
    return Path(store.path) / EVENTS_DIRNAME


def record_path(store, event_id: str) -> Path:
    return events_dir(store) / f"{_check_id(event_id)}.json"


def index_path(store) -> Path:
    return events_dir(store) / INDEX_NAME


def artifact_name(event_id: str, version: int) -> str:
    """`evt-E-001` / `evt-E-001.v2`（`result.check_name` 认的名字）。"""
    base = f"{ARTIFACT_PREFIX}{_check_id(event_id)}"
    return base if version <= 1 else f"{base}.v{version}"


def _check_id(event_id: str) -> str:
    text = str(event_id).strip()
    if not text.upper().startswith("E-"):
        raise EventError(f"事件号要写成 `E-001`（收到 {event_id!r}）")
    digits = text[2:]
    if not digits.isdigit() or int(digits) < 1:
        raise EventError(f"事件号要写成 `E-001`（收到 {event_id!r}）")
    return f"E-{int(digits):03d}"


# ---------------------------------------------------------------- 记录与索引


def read_record(store, event_id: str) -> dict:
    path = record_path(store, event_id)
    if not path.is_file():
        raise EventError(
            f"没有这个事件：{_check_id(event_id)} —— `mm-event-list` 能看到签字过的全部事件")
    return json.loads(path.read_text(encoding="utf-8"))


def _replace_atomically(path: Path, payload: str) -> None:
    # S-11：临时名带 pid。固定名 `.json.tmp` 会让两个进程交错写同一个临时文件，
    # 再被 `os.replace` 成一条撕裂的记录（`result._atomic_write` 早就带 pid 了）。
    tmp = path.with_suffix(f".json.tmp-{os.getpid()}")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, path)


def write_record(store, record: dict) -> None:
    directory = events_dir(store)
    directory.mkdir(parents=True, exist_ok=True)
    path = record_path(store, record["event_id"])
    _replace_atomically(
        path, json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2))


def list_records(store) -> list[dict]:
    directory = events_dir(store)
    if not directory.is_dir():
        return []
    records = []
    for path in sorted(directory.glob("E-*.json")):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    records.sort(key=lambda item: item.get("event_id", ""))
    return records


def _index_entry(record: dict) -> dict:
    """索引条目**只有这一份构造**：重建与"没有索引时的只读回退"共用它。

    否则删掉 `index.json` 之后输出会少几列（`signed_by` / `observed_at`）——而
    "删掉索引输出一样"正是"索引是派生物"的定义。
    """
    latest = record["versions"][-1]
    return {
        "name": record.get("name"),
        "version": int(latest["version"]),
        "artifact": str(latest["artifact"]),
        "members": int(latest["members"]),
        "signed_by": latest["signed_by"],
        "signed_at": latest["signed_at"],
        "observed_at": latest.get("observed_at"),
        "withdrawn": bool(record.get("withdrawn")),
    }


def _index_of_records(store) -> dict[str, dict]:
    """按事件记录现算一份索引（`rebuild_index` 与 `read_index` 的回退共用）。"""
    return {record["event_id"]: _index_entry(record) for record in list_records(store)}


def rebuild_index(store) -> dict:
    """扫 `.events/E-*.json` 重建 `index.json`（**派生物**，随时可以删）。"""
    index = _index_of_records(store)
    events_dir(store).mkdir(parents=True, exist_ok=True)
    _replace_atomically(
        index_path(store), json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2))
    return index


def read_index(store) -> dict:
    """读索引；**不自动重建**（读命令不写盘）。索引缺失就按记录现算一份（只读）。"""
    path = index_path(store)
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return _index_of_records(store)


def allocate_id(store) -> str:
    """下一个号：`E-<max+1>`（**自增**，与内容无关）。"""
    numbers = [int(record["event_id"][2:]) for record in list_records(store)
               if record.get("event_id", "").startswith("E-")]
    return f"E-{max(numbers, default=0) + 1:03d}"


# ---------------------------------------------------------------- 成员的读写


def member_keys(store, event_id: str, *, version: int | None = None) -> list[tuple[str, str]]:
    """取某一版的成员键（缺省最新版）。撤回**不**影响这里——`--event` 那一层才拒。"""
    from sentidb import result as result_module

    record = read_record(store, event_id)
    if version is None:
        entry = record["versions"][-1]
    else:
        matches = [item for item in record["versions"] if int(item["version"]) == int(version)]
        if not matches:
            raise EventError(f"{record['event_id']} 没有第 {version} 版")
        entry = matches[0]
    # **冻结的名单是"过去某一版"的快照**：库往后长了，它照样可读。
    result = result_module.read_result(store, str(entry["artifact"]), allow_stale=True)
    return [(str(row["kind"]), str(row["src_id"])) for row in result.rows]


def _write_members(store, event_id: str, version: int,
                   keys: list[tuple[str, str]]) -> str:
    from sentidb import result as result_module

    name = artifact_name(event_id, version)
    result_module.write_result(
        store, command="mm-event-sign", name=name, origin="keys",
        rows=[{"kind": kind, "src_id": src} for kind, src in sorted(set(keys))],
        # S-02：`kind` / `src_id` 恒在（`IDENTITY_COLUMNS`），这里再传一份会让
        # manifest 的 `result.columns` 出现 `['kind','kind','src_id','src_id']`。
        columns=(), synthetic=(), limit=len(keys), total=len(keys),
        force=True)
    return name


# ---------------------------------------------------------------- 签字 / 修订 / 撤回


def sign(store, *, members: list[tuple[str, str]], name: str | None,
         candidate_id: str | None, signed_by: str, head: int, observed_at: str,
         store_id: str, now: str) -> dict:
    """把一批成员签成一个**新事件**（`E-001`），返回记录。**不写审计**（命令层写）。"""
    unique = sorted({(str(kind), str(src)) for kind, src in members})
    if not unique:
        raise EventError("这份名单是空的：一个没有成员的事件不是一个事件（签名被拒）")
    event_id = allocate_id(store)
    # S-11（独占的一半）：`allocate_id` 是 `max+1`，两个进程同时签字会算出同一个号。
    # 这里用一次**独占创建**当锁：拿不到就说明别人正在签这个号 ⇒ 明确拒绝，不覆盖。
    lock = events_dir(store) / f".lock-{event_id}"
    events_dir(store).mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise EventError(
            f"另一个进程正在签 {event_id}（锁文件 {lock.name} 在）——等它结束再试，"
            "或确认那是崩溃留下的残留（那时删掉锁文件）") from None
    os.close(handle)
    record = {
        "event_id": event_id,
        "name": None if name is None else str(name).strip() or None,
        "candidate_id": candidate_id,
        "store_id": store_id,
        "created_at": now,
        "withdrawn": None,
        "versions": [],
    }
    _append_version(store, record, unique, signed_by=signed_by, head=head,
                    observed_at=observed_at, now=now, added=len(unique), removed=0,
                    note="签字")
    write_record(store, record)
    try:
        os.unlink(lock)
    except OSError:
        pass
    return record


def revise(store, *, event_id: str, add=(), remove=(), signed_by: str, head: int,
           observed_at: str, now: str) -> dict:
    """加/移成员 ⇒ **新版**（`v2`、`v3`…）。**不做原地修改**：每一版都冻结。

    返回 `(record, changed)`：`changed=False` 表示"一条成员都没动"（幂等返回旧记录）。
    **判据不能靠 `note` 文本**（B-06：`note == "签字"` 只有 v1 成立，v2 之后
    "没变化"永远匹配不上 ⇒ 写出假审计行 + 假回执）。
    """
    record = read_record(store, event_id)
    if record.get("withdrawn"):
        raise EventError(
            f"{event_id} 已经撤回（{record['withdrawn']['at']}，{record['withdrawn']['by']}）："
            "撤回的事件不能再改；要恢复请重新签一个")
    current = set(member_keys(store, event_id))
    added = {pair for pair in add} - current
    removed = current & set(remove)
    if not added and not removed:
        return record, False             # 没变化：不产生空版本（幂等），**不算改过**
    final = (current | added) - removed
    if not final:
        raise EventError(
            "改完一个成员都不剩：没有成员的事件不是一个事件。"
            "要标记「这不是事件」请用 `--withdraw`")
    _append_version(store, record, sorted(final), signed_by=signed_by, head=head,
                    observed_at=observed_at, now=now, added=len(added),
                    removed=len(removed), note=(f"+{len(added)} / -{len(removed)}"))
    write_record(store, record)
    return record, True


def events_of(store, kind: str, src_id: str) -> list[dict]:
    """**按实体反查事件归属**（B-9）：这个 key 出现在哪些已签字事件的哪些版本里。

    一个实体**可以属于多个事件**——v1 冻结之后又签了 v2，或者两个事件都收了它。
    **这不是错误，要全列出来**（每一条都带版本号，因为"哪一版"决定了当时的研究结论）。

    扫描 `.events/E-*.json` 的每条记录、每个版本：读该版本的成员名单（`allow_stale`，
    冻结的名单永远是"过去某一版"），命中就记一行。
    """
    target = (str(kind), str(src_id))
    found: list[dict] = []
    for record in list_records(store):
        for entry in record["versions"]:
            try:
                keys = member_keys(store, record["event_id"],
                                   version=int(entry["version"]))
            except Exception:                     # noqa: BLE001 - 坏版本跳过
                continue
            if target not in keys:
                continue
            found.append({
                "event_id": record["event_id"],
                "name": record.get("name"),
                "version": int(entry["version"]),
                "artifact": str(entry["artifact"]),
                "signed_by": entry.get("signed_by"),
                "observed_at": entry.get("observed_at"),
                "withdrawn": bool(record.get("withdrawn")),
            })
    return found


def withdraw(store, *, event_id: str, by: str, now: str, reason: str | None) -> dict:
    """标记撤回（**不删制品**）：撤回之后 `--event` 拒，`mm-event-list` 仍列出。"""
    record = read_record(store, event_id)
    if record.get("withdrawn"):
        return record
    record["withdrawn"] = {"at": now, "by": by,
                           "reason": None if reason is None else str(reason)}
    write_record(store, record)
    return record


def _append_version(store, record: dict, keys: list[tuple[str, str]], *,
                    signed_by: str, head: int, observed_at: str, now: str,
                    added: int, removed: int, note: str) -> None:
    version = len(record["versions"]) + 1
    artifact = _write_members(store, record["event_id"], version, keys)
    record["versions"].append({
        "version": version,
        "artifact": artifact,
        "members": len(keys),
        "head": int(head),
        # D-02 的显示口径：**观测时间**，不是 `#N`。`head` 仍然记下来（可核对）。
        "observed_at": observed_at,
        "signed_by": signed_by,
        "signed_at": now,
        "added": int(added),
        "removed": int(removed),
        "note": note,
    })
    record["observed_at"] = observed_at


# ---------------------------------------------------------------- 未签字的候选


def unsigned_candidates(store) -> dict:
    """扫 `.results/*.manifest.json`，找出 `mm-events` 写出、**还没被任何事件签过**的候选。

    判据：manifest 的 `rows.origin == "rows"`、合成列里有 `event_id`、
    `provenance.command` 是 `mm-events`。按候选摘要聚合，成员数取真实行数。
    """
    from sentidb import result as result_module

    signed = {record.get("candidate_id") for record in list_records(store)
              if record.get("candidate_id")}
    directory = result_module.results_dir(store)
    if not directory.is_dir():
        # **早返回也必须是这个函数的返回形状**：`{"candidates": […], "skipped": […]}`。
        # 曾经这里写的是 `return []`，与类型标注 `-> dict` 不一致；调用方
        # （`src/sentidb/mmcmd/event_entity.py`）按 dict 取键 ⇒ 全新库（还没跑过
        # `mm-events --into`、`.results/` 都不存在）上 `mm-event-list` 当场
        # `TypeError: list indices must be integers or slices, not str` 并退 1。
        # 那正是"新库的常态"，所以这条早返回被一条用例钉住。
        return {"candidates": [], "skipped": []}
    found: dict[str, dict] = {}
    skipped: list[dict] = []
    for path in sorted(directory.glob("*" + result_module.MANIFEST_SUFFIX)):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = manifest.get("rows") or {}
        if rows.get("origin") != "rows":
            continue
        if "event_id" not in (rows.get("synthetic") or ()):
            continue
        method = manifest.get("method") or manifest.get("provenance") or {}
        command = str(method.get("command") or "")
        if command != CANDIDATE_COMMAND:
            continue
        # 制品名 = 文件名去掉后缀（manifest 里没有 name 字段）
        name = str(rows.get("name") or
                   path.name[:-len(result_module.DATA_SUFFIX + result_module.MANIFEST_SUFFIX)])
        try:
            # B-02：候选制品是**那一刻的聚类结果**——库长过之后它当然"陈旧"，
            # 但这正是"巡"（发现还没签的候选）要读的东西。与 `member_keys` 读成员
            # 用 `allow_stale=True` 是同一个理由。
            result = result_module.read_result(store, name, allow_stale=True)
        except Exception as exc:                # noqa: BLE001 - 坏制品跳过，但要**说出来**
            skipped.append({"artifact": name, "reason": f"{type(exc).__name__}: {exc}"})
            continue
        for row in result.rows:
            digest = str(row.get("event_id") or "")
            if not digest:
                continue
            entry = found.setdefault(digest, {"candidate_id": digest, "members": 0,
                                              "artifacts": []})
            entry["members"] += 1
            if name not in entry["artifacts"]:
                entry["artifacts"].append(name)
    # 返回**结构**：候选 + 被跳过的制品 + 原因。静默吞异常会让
    # "未签字候选：0 组"变成一句谎话（B-02）。
    return {"candidates": [item for digest, item in sorted(found.items())
                           if digest not in signed],
            "skipped": skipped}
