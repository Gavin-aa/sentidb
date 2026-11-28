"""**行合并的唯一口径**（`sentidb/relational/merge.py`）——D-97 与它的同族问题。

## 这条 bug 是什么

一次观测只说它**说得到**的列。资料页（`members/{id}`）的响应里**没有** `follower_count`
这一列（真录制 33,425 份 / 0 份带它），投影出来是 `None`；而"整行替换"让这个 `None`
把列表投影给的 14,329 抹掉。真库的后果方向完全反了：`depth=0`（抓过资料页）的 32,566 个
用户**全部**没有粉丝数，`depth=1`（只在列表里出现）的 93,275 个用户全部有值。

第二条（更隐蔽）：`load_all_multimodel` 在**子目录**上再跑一遍会**降级**已有行——
列级合并只看"新值是不是 `None`"，而 `depth` 是从 1 覆盖 0 的（`1` 不是 `None`）、
`detail_state` 是从 `list` 覆盖 `full` 的。`_scratch/p02/mm_full` 里已经积了 245 行这样的
坏数据（集合对拍精确相等：pred-only 0 / actual-only 0）。

## 所以规则是两条，不是一条

1. **NULL 不覆盖已知值**：新值是 `None` 且旧值非 `None` ⇒ 保留旧值。要表达"清空"写空串
   `""`（库里本来就可区分：`headline` 实测 56,013 条空串、467 条 `NULL`）。
2. **来源单调**：`depth` 只允许**变小**（0 = 抓过资料页，比 1/2 更强）、`detail_state`
   只允许**升**（`full` > `list`）。已更强的行不许被更弱的一次观测降级。

## 判据（每条都写了"红的样子"）

| # | 判据 | 落点 | 红的样子 |
|---|---|---|---|
| M-1 | 先列表（有粉丝数）后资料页（没有该列）⇒ 粉丝数**仍在** | `corpus.ingest_raw` | 整行替换 ⇒ `follower_count` 变 `None` |
| M-2 | 先资料页、后**只有列表**的一批（子目录再跑一遍）⇒ `depth` 仍 0、`detail_state` 仍 `full` | `load_all_multimodel` | 不做来源单调 ⇒ 被降成 `1/list` |
| M-3 | 一条真录制走 `ingest_raw` 两遍（不同来源）后，逐列等于**手工按规则合并**的值 | `ingest_raw` + 真录制 | 合并口径与规则分叉（少一条 / 多一条） |
| M-4 | **正控制**：新值非 `None` 时必须覆盖旧值 | `merge_rows` + `ingest_raw` | "保护"写成"永不更新"（另一个 bug） |
| M-5 | 空串 `""` 是值不是缺失 ⇒ 用空串能真的把旧值改成空串 | `merge_rows` + `ingest_raw` | 把 `""` 当缺值过滤（`if value:` 那种） |

M-4 / M-5 是**正控制**：它们在"整行替换"的旧世界里也是绿的——它们钉的不是"有没有合并"，
而是"合并**没有变成**永不更新 / 没有把空串吃掉"。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentidb import corpus
from sentidb.identity import EntityKey
from sentidb.relational import loader, merge

ROOT = Path(__file__).resolve().parents[1]
#: 本机那份真录制（`data/` 被 `.gitignore` 排除 ⇒ 干净副本里没有 ⇒ M-3 跳过）。
RAW = ROOT / "data" / "crawl" / "raw"

#: 真录制里的那个用户（"计算机视觉CV"、`url_token=zhang-jianfang`）。
USER_ID = "000ef76d83e7134affc82c438b36a07c"
#: 列表页那份录制：`data/crawl/raw/` 里**装着这个用户**的一页关注列表（这一页给 14329）。
LISTING_PAGE = RAW / "a14f5579dc31823660e1083d47145f44__followees_p0.json"
#: 资料页那份录制（响应里**没有** `follower_count`）。
PROFILE_FILE = RAW / f"{USER_ID}__profile_p0.json"

needs_recordings = pytest.mark.skipif(
    not (LISTING_PAGE.is_file() and PROFILE_FILE.is_file()),
    reason="本机没有这两份真录制（data/ 被 .gitignore 排除）；M-3 只能在有录制的工作区里跑")


# ---------------------------------------------------------------- 现场：两份平台形状的响应
#
# 字段集照**真录制**写（`_USER_FIELDS` / `_USER_IGNORED` 里登记过的那些），不自己发明字段。
# 资料响应里**没有** `follower_count` 这一列——这不是"这次恰好缺"，是那一族端点从来不给。

def listing_payload(*, follower_count=12345, headline="列表里的签名", **overrides) -> dict:
    payload = {"id": USER_ID, "url_token": "zhang-jianfang", "name": "计算机视觉CV",
               "headline": headline, "gender": 0, "is_org": False,
               "vip_info": {"is_vip": False}, "type": "people",
               "follower_count": follower_count,
               # 列表投影比资料页多这两个计数（它们只在列表页出现）
               "answer_count": 579, "articles_count": 949}
    payload.update(overrides)
    return payload


def profile_payload(*, headline="资料页的签名", **overrides) -> dict:
    payload = {"id": USER_ID, "url_token": "zhang-jianfang", "name": "计算机视觉CV",
               "headline": headline, "gender": 0, "is_org": False,
               "vip_info": {"is_vip": False}, "type": "people"}
    payload.update(overrides)
    return payload


def _bytes(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _store(tmp_path):
    """一个**真的**多模型库（`user` 不可向量化 ⇒ 这条路上不需要 embedding 模型）。"""
    return loader.create_multimodel_store(tmp_path / "mm")


def _row(store) -> dict:
    row = store.get_row(EntityKey("user", USER_ID))
    assert row is not None, "这一行应该已经在库里（`ingest_raw` / `load_all_multimodel` 是一次提交）"
    return row


def _raw(tmp_path, name: str, files: dict[str, dict]) -> Path:
    directory = tmp_path / name
    directory.mkdir()
    for filename, payload in files.items():
        (directory / filename).write_text(json.dumps(payload, ensure_ascii=False),
                                          encoding="utf-8")
    return directory


# ---------------------------------------------------------------- M-1

def test_m1_a_profile_observation_without_the_column_keeps_the_listing_count(tmp_path):
    """**M-1**：先列表（`follower_count=12345`）后资料页（响应里没有该列）⇒ 粉丝数仍在。

    红的样子：`ingest_raw` 从空行起 + `put_row` 整行替换 ⇒ 第二次 put 把 `12345` 写成
    `None`。这正是真库 32,566 个 `depth=0` 用户全部没有粉丝数的机制（D-97）。
    """
    store = _store(tmp_path)
    try:
        corpus.ingest_raw(store, "user", USER_ID, _bytes(listing_payload()))
        assert _row(store)["follower_count"] == 12345, "第一步：列表页真的给了粉丝数"
        corpus.ingest_raw(store, "user", USER_ID, _bytes(profile_payload()))
        row = _row(store)
        # 资料页那一侧说的是"我这次没给这一列"，不是"这一列现在是空的"。
        assert row["follower_count"] == 12345, (
            f"资料页的响应里没有 follower_count 这一列，而它把已知值抹成了 "
            f"{row['follower_count']!r}——一次观测只说它**说得到**的列")
        # 资料页该胜出的那两列照旧胜出（合并不是"整行不覆盖"）。
        assert (row["depth"], row["detail_state"]) == (0, "full")
    finally:
        store.close()


# ---------------------------------------------------------------- M-2

def test_m2_a_listing_only_batch_does_not_downgrade_an_existing_profile_row(tmp_path):
    """**M-2**：先资料页、后**只有列表**的一批（子目录再跑一遍）⇒ `depth` 仍是 0、
    `detail_state` 仍是 `full`。

    红的样子：列级合并不看"来源强弱" ⇒ `depth` 被 1 覆盖、`detail_state` 被 `list` 覆盖。
    **光有"`None` 不覆盖"挡不住它**（`1` 不是 `None`）——这是审查者点出的那一条。
    `_scratch/p02/mm_full` 里已经积了 245 行这样的降级。
    """
    store = _store(tmp_path)
    try:
        only_profile = _raw(tmp_path, "batch1-profile",
                            {f"{USER_ID}__profile_p0.json": profile_payload()})
        loader.load_all_multimodel(store, only_profile)
        first = _row(store)
        assert (first["depth"], first["detail_state"]) == (0, "full"), "第一步：资料页进来了"

        only_listing = _raw(tmp_path, "batch2-listing",
                            {"a14f5579dc31823660e1083d47145f44__followees_p0.json":
                             {"data": [listing_payload()]}})
        loader.load_all_multimodel(store, only_listing)
        row = _row(store)
        assert (row["depth"], row["detail_state"]) == (0, "full"), (
            f"一个**只带列表页**的批次把这个用户降级成了 depth={row['depth']!r} / "
            f"detail_state={row['detail_state']!r}——已更强的行不许被更弱的一次观测降级")
        # 同一条观测里**新的**（原来没有的）值照样要收下：这不是"整行不覆盖"。
        assert row["follower_count"] == 12345
    finally:
        store.close()


# ---------------------------------------------------------------- M-3

def _merge_by_the_rules(old: dict, new: dict) -> dict:
    """**手工**按两条规则合并（**不调** `merge.merge_rows` —— 调了就成了自证）。

    这条函数是本文件的"独立真值"：它只认 D-97 那两条规则的字面意思。
    """
    out = dict(old)
    for column, value in new.items():
        if value is None and out.get(column) is not None:
            continue                        # 规则 1：NULL 不覆盖已知值
        out[column] = value
    # 规则 2：来源单调
    if new.get("depth") is not None and old.get("depth") is not None:
        if new["depth"] > old["depth"]:
            out["depth"] = old["depth"]     # depth 只允许变小
    rank = {"list": 1, "full": 2}
    if new.get("detail_state") in rank and old.get("detail_state") in rank:
        if rank[new["detail_state"]] < rank[old["detail_state"]]:
            out["detail_state"] = old["detail_state"]   # detail_state 只允许升
    return out


@needs_recordings
def test_m3_a_real_pair_lands_on_exactly_the_row_the_rules_say(tmp_path):
    """**M-3（同源对拍）**：一条真录制走 `ingest_raw` 两遍（不同来源）后，行的列值与
    "手工按规则合并"**逐列相等**。

    两份录制都是 `data/crawl/raw/` 里的真文件：列表页那份是这个用户所在的一页关注列表
    （`data[i]` 摘取 + 重新序列化，与 `tests/fixtures/zhihu/README.md` 同一个摘取方式），
    资料页那份是 `members/{id}` 的原始响应。

    红的样子：合并口径与规则分叉（少一条规则 ⇒ 某一列被抹；多一条规则 ⇒ 某一列该改没改）。
    """
    page = json.loads(LISTING_PAGE.read_text(encoding="utf-8"))
    listing = next(entry for entry in page["data"] if entry.get("id") == USER_ID)
    listing_bytes = json.dumps(listing, ensure_ascii=False).encode("utf-8")
    profile_bytes = PROFILE_FILE.read_bytes()

    store = _store(tmp_path)
    try:
        corpus.ingest_raw(store, "user", USER_ID, listing_bytes)
        first = _row(store)
        second = corpus.parse_raw("user", USER_ID, profile_bytes)
        corpus.ingest_raw(store, "user", USER_ID, profile_bytes)
        merged = _row(store)
    finally:
        store.close()

    expected = _merge_by_the_rules(first, second)
    assert merged == expected, (
        "真录制走了两遍之后的行，与「手工按规则合并」不逐列相等："
        + "、".join(f"{name}: {merged.get(name)!r} != {expected.get(name)!r}"
                    for name in loader.MM_SCHEMA["user"]
                    if merged.get(name) != expected.get(name)))
    # 现场读数：粉丝数来自**列表页**那份录制（这一页给的是 14329），资料页那一份里没有这一列。
    assert first["follower_count"] == listing["follower_count"] == 14329
    assert "follower_count" not in json.loads(profile_bytes.decode("utf-8"))
    assert merged["follower_count"] == 14329


# ---------------------------------------------------------------- M-4（正控制）

def test_m4_a_non_null_new_value_really_overwrites_the_old_one(tmp_path):
    """**M-4（正控制）**：新值**不是** `None` 时必须覆盖旧值。

    否则"保护"就变成了"永不更新"，那是**另一个** bug（比原 bug 更隐蔽：所有列都停在
    第一次观测上，而每一条读数看起来都很正常）。

    红的样子：把合并写成"已有值就跳过"（`if out.get(column) is not None: continue`）。
    """
    # ① 生产路径那一层：再一次观测到的粉丝数真的写进去了。
    store = _store(tmp_path)
    try:
        corpus.ingest_raw(store, "user", USER_ID, _bytes(listing_payload()))
        corpus.ingest_raw(store, "user", USER_ID,
                          _bytes(listing_payload(follower_count=999)))
        assert _row(store)["follower_count"] == 999, (
            "第二次观测明明给了 follower_count=999，库里却还是旧值——"
            "「NULL 不覆盖」不等于「已知值不更新」")
    finally:
        store.close()
    # ② 唯一实现那一层：纯字典合并，新值覆盖（同一句话，两处都成立）。
    assert merge.merge_rows({"follower_count": 12345}, {"follower_count": 999}) == {
        "follower_count": 999}


# ---------------------------------------------------------------- M-5

def test_m5_an_empty_string_is_a_value_so_it_can_clear_an_old_one(tmp_path):
    """**M-5**：空串 `""` 是**值**不是缺失 ⇒ 用空串能真的把旧值改成空串。

    库里的区分本来就是真的：`headline` 实测 56,013 条空串、467 条 `NULL`。把 `""` 当缺失
    过滤掉的实现会让"清空签名"这件事**永远做不到**，而两边都写 `NULL` 之后再也分不开。

    红的样子：`if value is None or value == ""` / `if value:` 这种过滤。
    """
    # ① 生产路径那一层：空串真的把库里那一列覆盖成了空串。
    store = _store(tmp_path)
    try:
        corpus.ingest_raw(store, "user", USER_ID, _bytes(listing_payload(headline="旧的签名")))
        assert _row(store)["headline"] == "旧的签名"
        corpus.ingest_raw(store, "user", USER_ID, _bytes(profile_payload(headline="")))
        assert _row(store)["headline"] == "", "空串被当成缺值吃掉了：清空再也表达不出来"
    finally:
        store.close()
    # ② 唯一实现那一层（同一句话，两处都成立）。
    assert merge.merge_rows({"headline": "旧的签名"}, {"headline": ""})["headline"] == ""


# ---------------------------------------------------------------- 合并规则本身的两条边界

def test_a_brand_new_row_is_taken_as_is():
    """没有旧行时不该凭空造值（第一次观测就是它本身）。

    红的样子：把 `merge_rows(None, …)` 写成"先造一行全 None 再合并"（那样"这次没说"与
    "库里有旧值"就分不开了）。
    """
    projected = loader.project_user(profile_payload())
    merged = merge.merge_rows(None, projected)
    assert merged["follower_count"] is None          # 这份响应真的没说这一列
    assert merged["depth"] == 0 and merged["detail_state"] == "full"
    assert merged == dict(projected)


def test_unknown_columns_from_the_old_row_are_kept():
    """旧行有、这次没有的列 ⇒ 留着（"这次没说"不等于"这次说是空"）。

    红的样子：`merge_rows` 只遍历 `incoming` 的键（旧行独有的列被静默丢掉）。
    """
    merged = merge.merge_rows({"src_id": "u-1", "found_via": "followee"}, {"name": "乙"})
    assert merged["found_via"] == "followee"
    assert merged["name"] == "乙"


# ---------------------------------------------------------------- 顺序只有一处定义

def test_the_source_strength_order_is_defined_once():
    """来源强弱的**顺序**只有一处定义（`merge.py`），装载器用的是同一批常量。

    红的样子：`merge.py` 里另写一套 `0 < 1 < 2`（或装载器自己再定义一遍）——两份顺序
    迟早分叉，而分叉的表现是"某一次装载把强行降级"，不会有任何东西报错。
    """
    assert (merge.DEPTH_FULL, merge.DEPTH_LIST, merge.DEPTH_BODY) == (0, 1, 2)
    assert (loader.DEPTH_FULL, loader.DEPTH_LIST, loader.DEPTH_BODY) == (
        merge.DEPTH_FULL, merge.DEPTH_LIST, merge.DEPTH_BODY)
    assert merge.DETAIL_RANK == {"list": 1, "full": 2}
