"""`state_digest`（内容级）与 `state_tag`（提交点级）—— D-94 的引擎侧判据。

## 这个文件钉的是一条**区分**，不是两个函数

06 的 E5 是全部理由：把 `answer.rows` 里一个字节改掉（`Q`→`R`，行数、文件长度、
JSON 合法性、UTF-8 都不变），`verify()` 的读数**逐字相同**、`lengths` 也**逐字相同**。
所以：

* `state_tag`（提交点级）在这种改动下**必须不变**——它只回答「提交点是同一个形状吗」；
* `content_digest`（内容级）在这种改动下**必须变**——它回答「已提交字节相同吗」。

任何一条判据只要允许「两个都变」或「两个都不变」，这一层就白做了。所以下面那条
`test_one_byte_inside_a_row_changes_the_digest_and_not_the_tag` 是**核心判据**：
它同时断两个方向，而且先证明「改的确实只是一个字节」（长度表、行数、可解析性都不变），
否则它证明不了任何事。

## 第二条核心判据：`store_id` 不参与

`store_id = sha256(绝对路径)[:12]`：同一份库拷到别处就换身份（06 的 E1）。可复现
判定要的是「这批字节」，所以拷一份之后**两个名字都必须一样**，而 `store_id` 必须不同
（那是「这确实是两份不同的副本」的对照，不是判定项）。

## 红的样子（每条都手工改坏验过，见提交信息）

* 把 `content_digest` 改成「只哈希文件名」⇒ 一字节那条红（digest 不变）；
* 把 `state_tag` 改成把字节也哈希进去 ⇒ 一字节那条红（tag 变了）；
* 把 `_read_prefix` 改成读**整个文件** ⇒ 孤儿尾巴那条红（尾巴进了摘要）；
* 去掉「短了就 `Corrupt`」那道闸 ⇒ 短文件那条红（静默按短的算出一个指纹）；
* 把 `schema.json` 从覆盖面里去掉 ⇒ schema 那条红（改声明而数据不变，摘要不变）。
"""
from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from sentidb import state_digest as SD
from sentidb.appdb import store_id as store_id_of
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.relational import loader
from sentidb.storage.segment_kind import Corrupt

DIM = 4
IDENTITY_KEYS = ("name", "model", "dim", "normalize", "query_instruction", "query_side")


def _build(path, rows=3):
    """一个小的多模型库：`answer` 有正文（好让「改一个字节」有地方改）。"""
    store = MultiModelStore(path)
    store.create()
    for i in range(rows):
        store.put_row(EntityKey("answer", 100 + i),
                      {"src_id": 100 + i, "body_text": f"Q{i}",
                       "voteup_count": i, "comment_count": i})
    return store


def _files(root):
    """目录里每个文件的字节摘要（`LOCK` 这种运行时文件也在内——它就是读数的一部分）。"""
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.iterdir()) if path.is_file()}


# ---------------------------------------------------------------- 两级名字的基本口径

def test_both_names_are_sixteen_hex_digits_and_stable(tmp_path):
    """同一库两次相同，且**位数/字符集**是定死的（16 位小写十六进制）。"""
    built = _build(tmp_path / "mm")
    try:
        digest, tag = SD.content_digest(built), SD.state_tag(built)
        assert digest == SD.content_digest(built), "同一个库两次算出的内容指纹不一样"
        assert tag == SD.state_tag(built), "同一个库两次算出的状态标记不一样"
        for value in (digest, tag):
            assert len(value) == SD.DIGEST_DIGITS == 16
            int(value, 16)                   # 不是十六进制就当场炸
            assert value == value.lower()
        # 两个名字回答的是两件事：相等的实现等于只做了一件事
        assert digest != tag
    finally:
        built.close()


def test_the_algorithm_strings_are_part_of_the_contract():
    """算法串是**契约的一部分**（06 的 C3）：换了算法，旧档案要判「不可比」不是「不同」。"""
    assert SD.STATE_TAG_ALGO == "sha256/commit/1"
    assert SD.CONTENT_DIGEST_ALGO == "sha256/bytes+schema/1"
    # 「不证明内容」那句话必须是**常量**（C1 抬头逐字印它，不许各处手写一份）
    assert "不证明内容" in SD.STATE_TAG_CAVEAT
    assert "提交点级" in SD.STATE_TAG_CAVEAT


def test_a_copy_elsewhere_keeps_both_names_but_changes_the_store_id(tmp_path):
    """**`store_id` 不参与可复现判定**（06 的 C7）：换目录只该换它自己。"""
    built = _build(tmp_path / "mm")
    try:
        digest, tag = SD.content_digest(built), SD.state_tag(built)
    finally:
        built.close()
    copy = tmp_path / "elsewhere"
    shutil.copytree(tmp_path / "mm", copy)

    original = MultiModelStore(tmp_path / "mm", recover="report")
    moved = MultiModelStore(copy, recover="report")
    try:
        assert SD.content_digest(original) == SD.content_digest(moved) == digest, (
            "同一份字节拷到另一个目录，内容指纹变了——那说明它读的是路径（或 store_id）")
        assert SD.state_tag(original) == SD.state_tag(moved) == tag
        assert store_id_of(tmp_path / "mm") != store_id_of(copy), (
            "对照组失效：两份副本的 store_id 竟然相同")
        # 正面读数：两个名字都不是 store_id 拼出来的
        ids = {store_id_of(tmp_path / "mm"), store_id_of(copy)}
        assert digest not in ids and tag not in ids
    finally:
        original.close()
        moved.close()


def test_state_tag_does_not_depend_on_the_key_order_inside_commit_json(tmp_path):
    """同一份提交点、**键序不同** ⇒ 同一个 `state_tag`（跨机器/跨版本也必须同标记）。

    06 §4.1 的契约是"提交点是同一个形状 ⇒ 同一个标记"。`commit.json` 是一个 JSON 对象：
    键序在磁盘上是字节、在进程里是 dict 的插入序，而 `_Committed.from_payload` **按文件
    顺序**建 dict（下面第一句就断言这一点，否则这条判据是空的）。把两层子表与顶层都倒过来，
    "实现依赖 dict 顺序"就会算出另一个标记——审查 M1 删掉的 `sorted()` 之所以绿，是因为
    `json.dumps(sort_keys=True)` 在同一根轴上再兜了一次底（**只剩它**也能算对）；两层都没了
    才会红（提交信息里记了这次手工变异）。

    `content_digest` 不跟着变：`commit.json` 不在 `lengths` 里、也不是 `schema.json`——
    两枚名字回答的是两件事，这条顺带把这句话钉住。
    """
    built = _build(tmp_path / "mm")
    try:
        tag_before = SD.state_tag(built)
        digest_before = SD.content_digest(built)
    finally:
        built.close()

    path = tmp_path / "mm" / "commit.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    original_bytes = path.read_bytes()
    names_backwards = list(reversed(list(original["lengths"])))
    reordered = dict(reversed(list(original.items())))
    reordered["lengths"] = {name: original["lengths"][name] for name in names_backwards}
    reordered["committed_rows"] = {
        kind: rows for kind, rows in reversed(list(original["committed_rows"].items()))}
    path.write_bytes((json.dumps(reordered, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    assert path.read_bytes() != original_bytes, "夹具失效：倒序之后字节没变"
    assert json.loads(path.read_text(encoding="utf-8")) == original, "夹具失效：内容被改了"

    reopened = MultiModelStore(tmp_path / "mm", recover="report")
    try:
        # 读回来的是文件里的顺序（不是被归一过的）——否则"键序"根本不是变量。
        assert list(reopened.commit_point["lengths"]) == names_backwards
        assert SD.state_tag(reopened) == tag_before, (
            "commit.json 只换了键序、内容一个字没变，state_tag 却变了——"
            "它依赖 dict 的迭代顺序，两台机器上序列化顺序不同的同一份库会拿到两个标记")
        assert SD.content_digest(reopened) == digest_before, (
            "commit.json 不在摘要的覆盖面里，换键序不该动内容指纹")
    finally:
        reopened.close()


# ---------------------------------------------------------------- 核心判据：一字节

def test_one_byte_inside_a_row_changes_the_digest_and_not_the_tag(tmp_path):
    """**核心判据**：同长度改一个字节 ⇒ `content_digest` 变、`state_tag` 不变。

    先把「这真的只是一字节改动」证明掉（否则这条判据会在「结构变了」的现场恒真）：
    文件长度表逐字不变、行数不变、每一行仍然解析得出来、UTF-8 仍然合法。
    """
    built = _build(tmp_path / "mm")
    before = SD.content_readout(built)
    tag_before = SD.state_tag(built)
    lengths_before = built.commit_point["lengths"]
    rows_before = [row for _key, row in built.all_rows("answer")]
    built.close()

    path = tmp_path / "mm" / "answer.rows"
    raw = path.read_bytes()
    marker = b'"Q1"'
    assert raw.count(marker) == 1, "夹具失效：`Q1` 在行段里不是恰好一次"
    at = raw.index(marker)
    path.write_bytes(raw[:at] + b'"R1"' + raw[at + len(marker):])
    assert path.stat().st_size == len(raw), "改动的长度变了——那就不是「一字节」了"

    reopened = MultiModelStore(tmp_path / "mm", recover="report")
    try:
        # ① 改动是「同长度、同结构」的（06 的 E5 口径）
        assert reopened.commit_point["lengths"] == lengths_before, (
            "测试改动了文件的长度")
        rows_after = [row for _key, row in reopened.all_rows("answer")]
        assert len(rows_after) == len(rows_before) == 3
        assert [row["src_id"] for row in rows_after] == \
            [row["src_id"] for row in rows_before]
        assert rows_after[1]["body_text"] == "R1", "人眼可见的那一格没变"
        # ② 内容级：变
        after = SD.content_readout(reopened)
        assert after["state_digest"] != before["state_digest"], (
            "改了一个字节而内容指纹没变——摘要没有盖住行段字节")
        assert after["bytes_hashed"] == before["bytes_hashed"], (
            "同长度改动不该改字节数；变了说明两次数到的不是同一批字节")
        # ③ 提交点级：**不变**（一字节改动动摇不了 lengths/head/next_seq）
        assert SD.state_tag(reopened) == tag_before, (
            "state_tag 在一字节改动下变了——它把内容也算进去了，"
            "那就与 content_digest 重复，而且会让「提交点相同」这句话失去意义")
        # ④ 两次读同一个改过的库仍然相同（读的时候别再抖出别的东西来）
        assert SD.content_digest(reopened) == after["state_digest"]
    finally:
        reopened.close()


# ---------------------------------------------------------------- 覆盖面与「读多少字节」

def test_an_orphan_tail_beyond_the_committed_length_is_not_hashed(tmp_path):
    """提交点之后多出来的字节是**孤儿尾巴**（崩在一笔提交中间）：不进摘要、不报错。"""
    built = _build(tmp_path / "mm")
    try:
        before = SD.content_readout(built)
        path = tmp_path / "mm" / "answer.rows"
        tail = b"\x00orphan tail from a crash"
        with open(path, "ab") as handle:
            handle.write(tail)
        assert path.stat().st_size == len(path.read_bytes()) > 0
        after = SD.content_readout(built)
        assert after["bytes_hashed"] == before["bytes_hashed"], (
            "孤儿尾巴进了摘要：摘要读的是整个文件，不是提交点里那一段")
        assert after["state_digest"] == before["state_digest"]
    finally:
        built.close()


def test_a_file_shorter_than_the_commit_point_is_corrupt(tmp_path):
    """提交点说 N 字节、盘上只有 N-1 ⇒ `Corrupt`，**不许**按短的算。"""
    built = _build(tmp_path / "mm")
    try:
        path = tmp_path / "mm" / "answer.rows"
        path.write_bytes(path.read_bytes()[:-1])
        with pytest.raises(Corrupt, match="短"):
            SD.content_digest(built)
    finally:
        built.close()


def test_a_missing_committed_file_is_corrupt(tmp_path):
    """提交点说有的文件盘上没了 ⇒ `Corrupt`，不许当成「0 字节」混过去。"""
    built = _build(tmp_path / "mm")
    try:
        (tmp_path / "mm" / "versions-by-key.tsv").unlink()
        with pytest.raises(Corrupt, match="盘上没有这个文件"):
            SD.content_digest(built)
    finally:
        built.close()


def test_the_schema_is_part_of_the_digest(tmp_path):
    """`schema.json` 进摘要：数据一个字节不改、只改声明（同一份 JSON 的另一种排版）⇒ 指纹变。

    为什么必须盖住它：列集与二级索引声明会改 `verify()` 的结构口径与查询计划，
    「字节相同、声明不同」的两份库不是同一个状态。而 `state_tag` **不该**跟着变
    （`schema.json` 不在 `lengths` 里）。
    """
    built = _build(tmp_path / "mm")
    try:
        before = SD.content_readout(built)
        tag_before = SD.state_tag(built)
    finally:
        built.close()

    meta = tmp_path / "mm" / "schema.json"
    payload = json.loads(meta.read_text(encoding="utf-8"))
    meta.write_text(json.dumps(payload, ensure_ascii=False, indent=4) + "\n",
                    encoding="utf-8")
    assert json.loads(meta.read_text(encoding="utf-8")) == payload   # 语义没变

    reopened = MultiModelStore(tmp_path / "mm", recover="report")
    try:
        after = SD.content_readout(reopened)
        assert after["state_digest"] != before["state_digest"], (
            "schema.json 换了字节而内容指纹没变——覆盖面漏了它")
        assert after["bytes_hashed"] > before["bytes_hashed"]
        assert SD.state_tag(reopened) == tag_before, (
            "schema.json 进了 state_tag——它不在 lengths 里，进不去也不该进去")
    finally:
        reopened.close()


def test_the_readout_counts_exactly_the_bytes_it_hashed(tmp_path):
    """`bytes_hashed` = `lengths` 之和 + `schema.json` 的整份大小（读数与口径同一处）。"""
    built = _build(tmp_path / "mm")
    try:
        point = built.commit_point
        readout = SD.content_readout(built)
        schema_size = (built.path / "schema.json").stat().st_size
        assert readout["bytes_hashed"] == sum(point["lengths"].values()) + schema_size
        assert readout["algorithm"] == SD.CONTENT_DIGEST_ALGO
    finally:
        built.close()


def test_reading_a_state_digest_writes_nothing(tmp_path):
    """读摘要**不写盘**（连 `LOCK` 都不许落下）：它是只读诊断，不是开库写路径。"""
    built = _build(tmp_path / "mm")
    built.close()
    before = _files(tmp_path / "mm")
    read_only = MultiModelStore(tmp_path / "mm", recover="report")
    try:
        SD.content_digest(read_only)
        SD.state_tag(read_only)
    finally:
        read_only.close()
    assert _files(tmp_path / "mm") == before, "算一次摘要改了盘上的字节"


# ---------------------------------------------------------------- 模型身份六键

class _FullModel:
    """声明齐全的桩：六格里五格能直接读，`normalize` 靠实测（单位向量 ⇒ True）。"""

    dim = DIM
    model_name = "demo/full-model"
    query_instruction = "为这个句子生成表示："

    def embed(self, texts):
        import numpy as np
        return np.tile([1.0, 0.0, 0.0, 0.0], (len(texts), 1))

    def embed_query(self, texts):
        return self.embed(texts)


class _UnnormalizedModel:
    """没有声明、而且**真的没归一化**的桩：实测那一路必须报 `False`（不是猜 True）。"""

    dim = DIM

    def embed(self, texts):
        import numpy as np
        return np.tile([0.1, 0.0, 0.0, 0.0], (len(texts), 1))


class _DeclaredNotNormalized:
    """声明 `normalize_embeddings = False`，但返回的是单位向量：**声明优先于实测**。"""

    dim = DIM
    normalize_embeddings = False

    def embed(self, texts):
        import numpy as np
        return np.tile([1.0, 0.0, 0.0, 0.0], (len(texts), 1))


def test_a_new_store_records_the_six_identity_keys(tmp_path):
    """建库那一刻把**六格**写进 `schema.json`，且**重新打开**读得到同一份（盘是权威）。"""
    built = loader.create_multimodel_store(tmp_path / "mm", embedding=_FullModel())
    built.close()

    payload = json.loads((tmp_path / "mm" / "schema.json").read_text(encoding="utf-8"))
    assert payload["embedding"] == {
        "name": "_FullModel",
        "model": "demo/full-model",
        "dim": DIM,
        "normalize": True,
        "query_instruction": "为这个句子生成表示：",
        "query_side": "query",
    }
    reopened = MultiModelStore(tmp_path / "mm")
    try:
        assert reopened.embedding_recorded == "_FullModel"      # 既有那一格没变
        assert reopened.embedding_identity == payload["embedding"]
        assert tuple(reopened.embedding_identity) == IDENTITY_KEYS, (
            "六键的顺序/键集变了——`mm-info` 与 `mm-repro` 按这一份读")
    finally:
        reopened.close()


def test_the_normalize_flag_is_measured_when_the_model_does_not_declare_it(tmp_path):
    """没有声明时**实测**：单位向量 ⇒ True，非单位向量 ⇒ False（不是一刀切写 True）。"""
    unit = loader.create_multimodel_store(tmp_path / "unit", embedding=_FullModel())
    loose = loader.create_multimodel_store(tmp_path / "loose",
                                          embedding=_UnnormalizedModel())
    try:
        assert unit.embedding_identity["normalize"] is True
        assert loose.embedding_identity["normalize"] is False, (
            "没归一化的模型被记成 True——那一格就成了猜的")
    finally:
        unit.close()
        loose.close()


def test_a_declared_flag_wins_over_the_probe(tmp_path):
    """声明优先：模型自己说「没归一化」，探针量到单位长度也照声明的写。"""
    declared = loader.create_multimodel_store(tmp_path / "mm",
                                             embedding=_DeclaredNotNormalized())
    try:
        assert declared.embedding_identity["normalize"] is False
    finally:
        declared.close()


def test_a_model_with_no_embed_query_declares_the_document_side(tmp_path):
    """`query_side` 是**代码路径的声明**：没有 `embed_query` ⇒ 引擎会回退到文档侧。"""
    model = _UnnormalizedModel()
    assert not hasattr(model, "embed_query")
    built = loader.create_multimodel_store(tmp_path / "mm", embedding=model)
    try:
        assert built.embedding_identity["query_side"] == "document"
        assert built.embedding_identity["query_instruction"] is None
        assert built.embedding_identity["model"] is None, (
            "没有 model_name 的桩被记了一个猜出来的模型名")
    finally:
        built.close()


def test_an_old_library_reads_six_unknowns_instead_of_guessing(tmp_path):
    """老库（`schema.json` 没有 `embedding` 段）⇒ 六格全 `None`，`embedding_recorded is None`。

    `None` 是「这一项没有值」，不是「没有这一项」：六键恒在，调用方不必为老库分支。
    """
    built = MultiModelStore(tmp_path / "mm")
    built.create()                            # 不给 embedding_name = 建库时没说是谁
    built.close()
    payload = json.loads((tmp_path / "mm" / "schema.json").read_text(encoding="utf-8"))
    assert "embedding" not in payload, "没记模型却写了一段——`create` 的裁定的反例"
    reopened = MultiModelStore(tmp_path / "mm")
    try:
        assert reopened.embedding_recorded is None
        assert reopened.embedding_identity == {key: None for key in IDENTITY_KEYS}
    finally:
        reopened.close()


def test_the_identity_is_frozen_after_create_and_data_does_not_move_it(tmp_path):
    """身份建库即冻结：写数据只该动**内容/提交点**两个名字，不动六格。"""
    built = loader.create_multimodel_store(tmp_path / "mm", embedding=_FullModel())
    try:
        before = built.embedding_identity
        digest_before = SD.content_digest(built)
        tag_before = SD.state_tag(built)
        built.put_row(EntityKey("answer", 7),
                      {"src_id": 7, "body_text": "新增一行", "voteup_count": 1,
                       "comment_count": 0})
        assert built.embedding_identity == before, "写数据改动了模型身份"
        assert SD.content_digest(built) != digest_before, "加了行而内容指纹没变"
        assert SD.state_tag(built) != tag_before, "加了行而提交点标记没变"
        with pytest.raises(ValueError, match="已经建过"):
            built.create()
    finally:
        built.close()


def test_an_identity_with_an_unknown_key_is_refused(tmp_path):
    """多写一格**当场报错**：静默丢掉它等于让那一格从此不存在。"""
    built = MultiModelStore(tmp_path / "mm")
    try:
        with pytest.raises(ValueError, match="不认识的键"):
            built.create(embedding_name="X", embedding_identity={"nope": 1})
        with pytest.raises(ValueError, match="必须是 dict"):
            built.create(embedding_name="X", embedding_identity=["name"])
    finally:
        built.close()
