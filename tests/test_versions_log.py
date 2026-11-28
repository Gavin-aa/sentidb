"""`versions.log`（事实来源）与 `versions-by-key.tsv`（可从前者重建）的契约。

判据来源：spec-1 §6.2 第 2 / 第 3 条 + `KIND_CODE` 表；`DECISIONS` D-05 / D-02。

## 三处与计划原文不同、且**必须**不同的地方

1. **夹具不许用 `comment`**：`create()` 不给 schema 时用 `DEFAULT_SCHEMA`，那张表里
   **没有 `comment`**（`identity` 有这种实体、默认 schema 没有这张表）⇒ `_columns_of`
   当场 `ValueError`，那条用例永远红在夹具上。这里用 `answer` / `question`。
2. **`.tsv` 的 `_recover` 截到 `lengths`，不是"最后一个 `\\n`"**：与 `DECISIONS`
   D-29 / D-32 对 `vector_dead.log` / 墓碑的裁定同一条规则——按"最后一个 `\\n`"截
   会**保留提交点之外的行**。`\\n` 只作**校验**：`lengths` 落在行中间 ⇒ `Corrupt`
   （`size == want` 与 `size > want` **两格都校验**）。
   （spec-1 §6.2 第 3 条那一格写的是"截到最后一个 `\\n`"，与同节第 2 条、§3.2 以及
   D-29 / D-32 打架；本文件按裁定侧实现，冲突见 Task 报告。）
3. **`version_records()` 的 `kind` 是名字（str），不是 u8 码**：`versions.log` 里的
   `kind` 是 `KIND_CODE` 的码，只读口把它翻回名字——T-f 的区间反查按名字用。

## 已知缺口：这一格的变异体**还没有**（不假装覆盖了）

`scripts/mutation_*` 里**没有任何一条**对应下面这些新函数：`_write_versions` /
`_register_version` / `_load_versions` / `_check_version_index_boundary` /
`rebuild_version_index` / `_forget_read_caches` 的版本账那一半。⇒ 它们"能不能被杀"
本轮**无法测量**；这不等于"用例已经覆盖了它们"。补变异体是另一笔活（审查者的话：
这不是"漏用例"，是"这一格还没有变异体"）。

**一条已知的等价变异（裁定：预期存活，不为它加结构断言）**：
"`_load_versions()` 挪到 `_recover()` 之前"——**挪前挪后都不红**。原因不是判据松，而是
真正承重的保护是"**读侧按 `lengths` 切片**"（本文件
`test_reads_mid_transaction_do_not_see_uncommitted_version_rows` 钉着它）：未提交的 17 B
尾巴读不进来，与 `_recover` 跑没跑无关。加载点先后是**防御性顺序**；为它加一条"记先后"
的结构断言只是把无关实现细节钉死，守不住任何真实后果。
"""
import json
import struct

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm

REC = struct.Struct("<BQII")        # kind:u8 + seq:u64 + start_row:u32 + n_rows:u32 = 17 B
ROWS_DEL = 17                       # 一条记录的字节数（名字里不带"两个数字不一致"的风险）

VERSIONS = "versions.log"
VERSIONS_BY_KEY = "versions-by-key.tsv"


def versions_bytes(root):
    path = root / VERSIONS
    return path.read_bytes() if path.exists() else b""


def make_question(store, src_id, title="t"):
    """一条**有问题表**（`DEFAULT_SCHEMA` 里有它）、有向量的最小实体。"""
    store.put(EntityKey("question", src_id), row={"src_id": src_id, "title": title},
              vector=[0.1, 0.2, 0.3, 0.4])


def tsv_lines(root):
    return (root / VERSIONS_BY_KEY).read_text(encoding="utf-8").splitlines()


def retarget(root, name, size):
    """把提交点里某个名字的长度改成 `size`（照 `tests/test_unified_commit.py` 的 `_retarget`）。

    不做这一步，`_recover` 会按旧长度把新写的字节截掉 ⇒ 用例红在"文件短了"而不是判据。
    """
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ================================================================ KIND_CODE（D-05）

def test_kind_code_is_an_explicit_table_of_exactly_six_kinds():
    """`DECISIONS` D-05：显式常量表，**6 项**（`_Kind` 有 7 个成员，`follow` 不写）。

    红的样子：用 `list(_Kind).index()` 生成**且不跳过 `follow`** ⇒ 表里会出现 7 项
    （或 0 起算，与 `seq=0` 撞）；或把 `follow` 写进去 ⇒ 下游 `Σ n_rows` 的求和域多一个
    恒 0 的 kind。

    ⚠️ **这条判据抓不到"跳过 `follow` 再 enumerate"的写法**：`_Kind` 的声明序是
    user, question, answer, article, pin, **follow**, comment，跳掉 `follow` 之后
    `comment` 恰好落在 6、其余也恰好是 1–5 ⇒ 与显式表**同值**（源码里那句"老实说"
    与这里同一件事）。挡它得能改 `_Kind`，本轮做不到；这条只挡最粗的那种写法。
    """
    assert set(mm.KIND_CODE) == {"user", "question", "answer", "article", "pin", "comment"}
    assert "follow" not in mm.KIND_CODE
    assert sorted(mm.KIND_CODE.values()) == [1, 2, 3, 4, 5, 6]
    assert mm.KIND_CODE["user"] == 1 and mm.KIND_CODE["comment"] == 6
    # 码 → 名字必须是这张表的**反函数**（加载 `versions.log` 只认它；抄第二份迟早漂）
    assert mm.KIND_NAME == {code: name for name, code in mm.KIND_CODE.items()}


# "加载时全覆盖校验"（`set(KIND_CODE) == identity.HAS_ROW 的键集`）**不写成 pytest 用例**：
# 它在 `multimodel` **模块导入时**就 `raise RuntimeError`（不是 `assert`：`python -O` 下
# assert 会消失，而那句话承诺的正是"导入时就炸"），而用例判不动另一侧（要判"表里少了
# 一项"得能改 `_Kind`）⇒ 写成用例会是空转判据（charter §9 原则 2）。


# ================================================================ versions.log（17 B，无头）

def test_one_commit_writes_exactly_one_seventeen_byte_record(tmp_path):
    """17 字节、无头；字段解出来等于 (kind_code, seq, start_row, n_rows)。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    head = store.head
    store.close()

    raw = versions_bytes(tmp_path)
    assert len(raw) == ROWS_DEL, f"一条记录必须正好 17 B，实际 {len(raw)}"
    code, seq, start_row, n_rows = REC.unpack(raw)
    assert code == mm.KIND_CODE["question"]
    assert seq == head == 1
    assert (start_row, n_rows) == (0, 1)
    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert payload["lengths"][VERSIONS] == ROWS_DEL, "`versions.log` 必须进 `lengths`"
    assert payload["lengths"][VERSIONS_BY_KEY] == (
        tmp_path / VERSIONS_BY_KEY).stat().st_size, "派生索引也进 `lengths`"


def test_two_commits_append_two_records_and_lengths_tracks_the_file(tmp_path):
    """进 `lengths`（值 = 总字节数）；两次提交 ⇒ 两条记录、`seq` **严格递增**。

    断言写成"非降 + 互不相同"而不是 `sorted(...)`：后者对 `[1, 1]` 也成立（"严格"两个字
    就没兑现）。这里两次提交拿到的是两个号，`1 < 2`。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    make_question(store, 9002)
    store.close()

    raw = versions_bytes(tmp_path)
    assert len(raw) == 2 * ROWS_DEL
    recs = [REC.unpack_from(raw, i) for i in range(0, len(raw), ROWS_DEL)]
    seqs = [r[1] for r in recs]
    assert seqs == sorted(seqs), f"seq 必须按文件顺序非降：{seqs}"
    assert len(set(seqs)) == len(seqs), f"两次提交是两个号（严格递增），实际 {seqs}"
    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert payload["lengths"][VERSIONS] == len(raw)


def test_a_batch_commit_shares_one_seq_and_merges_only_contiguous_same_key_runs(tmp_path):
    """一笔提交 = 一个 `seq`；**合并要同 kind + 同 key + 同 seq + 行号正好接上**四条同时成立。

    这一条同时钉住"不许跨 key 合并"：`question 9001` 与 `question 9002` 在批里相邻，
    若合成一条 2 宽区间，`versions-by-key.tsv`（一行一个区间、只带一个 `src_id`）就只能
    写其中一个 key ⇒ 另一个 key 凭空少一版，而**没有任何判据抓得到**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("answer", 5), row={"src_id": 5, "body_text": "c"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    raw = versions_bytes(tmp_path)
    recs = [REC.unpack_from(raw, i) for i in range(0, len(raw), ROWS_DEL)]
    assert [r[1] for r in recs] == [1, 1, 1], f"整笔共用一个 seq，实际 {recs}"
    # `start_row` 是**该 kind 自己的行段**里的行号（一个 kind 一个段）⇒ question 的两次写
    # 是 0、1，answer 那次是 0。三个 key 各不相同 ⇒ **三行、各 1 宽**，一行都不许合并。
    assert [(r[0], r[2], r[3]) for r in recs] == [
        (mm.KIND_CODE["question"], 0, 1),
        (mm.KIND_CODE["question"], 1, 1),
        (mm.KIND_CODE["answer"], 0, 1)], (
        f"三个不同 key（其中两个同 kind 且相邻）不许合并成一条宽区间：{recs}")
    assert sum(r[3] for r in recs) == 3


def test_the_same_key_twice_in_one_commit_is_two_ranges(tmp_path):
    """同一笔里同一个身份写两次：**两次写是两个区间**（中间隔着别的 kind 的写）。

    合并只认"本笔登记表里**紧邻的那一条**"：中间夹了 `answer` 的写之后，"接上"就不成立。
    只按"同 kind + 同 seq"合并的实现会把这两次写合成一条 2 宽区间（而 `start_row` 只有
    一个 ⇒ 另一行没有任何版本行盖住）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "一"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 5), row={"src_id": 5, "body_text": "夹在中间"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "二"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    raw = versions_bytes(tmp_path)
    recs = [REC.unpack_from(raw, i) for i in range(0, len(raw), ROWS_DEL)]
    assert [(r[0], r[2], r[3]) for r in recs] == [
        (mm.KIND_CODE["question"], 0, 1),
        (mm.KIND_CODE["answer"], 0, 1),
        (mm.KIND_CODE["question"], 1, 1)], (
        f"同一身份在**不相邻**的两次提交位置 ⇒ 必须是两个区间：{recs}")


def test_an_unknown_kind_code_is_refused_at_load(tmp_path):
    """加载时**全覆盖校验**：`set(KIND_CODE) == 6 个有行段的 kind`，码不在表里 ⇒ `CORRUPT`。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / VERSIONS
    raw = bytearray(versions_bytes(tmp_path))
    raw[0] = 99                                     # 表里没有这个码
    path.write_bytes(bytes(raw))
    retarget(tmp_path, VERSIONS, len(raw))

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "CORRUPT" in str(caught.value)
    assert VERSIONS in str(caught.value), "报错必须点名文件（`Corrupt` 的另一半是文件名）"


def test_a_torn_record_is_refused_at_load(tmp_path):
    """`n % 17 != 0` ⇒ `CORRUPT`（**加载**这一侧必须报错）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / VERSIONS
    raw = versions_bytes(tmp_path)
    path.write_bytes(raw + b"\x01\x02")             # 2 B 残尾
    retarget(tmp_path, VERSIONS, len(raw) + 2)

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "CORRUPT" in str(caught.value)
    assert "残尾 2 字节" in str(caught.value), "报错必须说出残尾几字节（不是笼统的『文件坏了』）"


def test_an_uncommitted_tail_is_not_loaded_as_a_committed_version(tmp_path):
    """`versions.log` 的**未提交尾巴**不许被当成一条已提交的版本（N1）。

    这条守的是**"读侧必须按 `lengths` 切片"**这一件事：`_load_versions()` 只读提交点里
    记的那一段（`_read_version_log(committed_size=…)`），所以手工造出来的、格式完全合法
    的 17 B 尾巴读不进来；**删掉那道切片会红**。

    ⚠️ 它**不**守"加载点在 `_recover()` 之后"：夹具这里已经成功提交过一条 question
    ⇒ `lengths["versions.log"] == 17`，按长度切片本来就挡住了那条尾巴，与 `_recover`
    跑没跑无关。把 `_load_versions()` 挪到 `_recover()` 之前因此是**等价变异**（spec 复审
    实测在 `344327d` 的夹具上不红；M5 把默认值改成 `.get(..., 0)` 之后连"键不存在"那一格
    也读 0）。加载点先后是**防御性顺序**，别为它加结构断言、也别把顺序当成保护。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    committed = versions_bytes(tmp_path)
    assert len(committed) == ROWS_DEL, "夹具前提：第一条已经提交"
    # 模拟"17 B 写完了、还没换提交点就被杀"：记录格式**完全合法**（否则错实现也会报错）。
    (tmp_path / VERSIONS).write_bytes(
        committed + REC.pack(mm.KIND_CODE["question"], 2, 1, 1))
    with open(tmp_path / VERSIONS_BY_KEY, "ab") as handle:      # TSV 的未提交行同样没记账
        handle.write(f"question\t{mm._sort_key(9002)}\t1\t1\t2\n".encode("utf-8"))
    # **不** retarget：提交点里记的仍是旧的 17 B / 旧行数。

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        records = again.version_records()
        assert len(records) == 1, f"未提交的尾巴被当成一条版本了：{records}"
        assert records[0].seq == 1, f"最后一条必须是已提交的那个 seq：{records}"
        assert again.version_index_size() == 1, "TSV 的未提交行同样不许进索引"
        assert dict(again.recovered_tails).get(VERSIONS) == ROWS_DEL, (
            "夹具前提：那 17 B 真的被 `_recover` 当成尾巴丢掉了")
    finally:
        again.close()


def test_a_commit_which_writes_no_row_creates_no_version_file(tmp_path):
    """派生**行**的一笔才写版本账：纯边提交**一个字节都不写、也不创建文件**。

    无条件写 `b""` 会造出 0 字节文件并 `_note` 进 `lengths`，改变"边库的文件集合"。

    ⚠️ 这条用例**不是**"实现前就恒绿"的那种：前半段（纯边提交 ⇒ 没有文件、`lengths`
    里也没有键）确实在实现前也成立，但**后半段**（有行的提交之后恰好 17 B）在实现前
    文件根本不存在 ⇒ 必红。真正"只靠前半段就恒真"的是那四条"没有文件"的断言，
    后半段才是这条用例的严格性来源。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_edge("follow", "a" * 32, "b" * 32)
    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert VERSIONS not in payload["lengths"]
    assert VERSIONS_BY_KEY not in payload["lengths"]
    assert not (tmp_path / VERSIONS).exists(), "没有版本的那一笔不许创建 versions.log"
    assert not (tmp_path / VERSIONS_BY_KEY).exists()

    # 一条**有行**的提交之后版本账出现；再一条纯边提交**不许追加任何字节**。
    store.put(EntityKey("user", "a" * 32), row={"name": "A"})
    committed = versions_bytes(tmp_path)
    assert len(committed) == ROWS_DEL
    store.put_edge("follow", "b" * 32, "a" * 32)
    store.close()
    assert versions_bytes(tmp_path) == committed, "纯边提交不许动 versions.log"


def test_a_rolled_back_commit_leaves_no_version_record(tmp_path):
    """**回滚也要清掉本笔的登记表**（`_rollback` 与 `_commit_atomically` 两处都要清）。

    不清的话，下一笔会把**已回滚那一笔**的版本行写进事实来源：行已经截掉了，
    `versions.log` 里却多一条区间 ⇒ `Σ n_rows` 比实际行数多。而 `verify()` 不看
    `versions.log` ⇒ **绿着错、零判据**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    with pytest.raises(RuntimeError, match="_fail_after='vector'"):
        store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "坏的"},
                  vector=[0.1, 0.2, 0.3, 0.4], _fail_after="vector")
    assert versions_bytes(tmp_path) == b"", "回滚要把这一笔写下的版本行截回提交点"
    assert not (tmp_path / VERSIONS_BY_KEY).exists() or (
        tmp_path / VERSIONS_BY_KEY).stat().st_size == 0

    make_question(store, 9001)                       # 重新提交同一笔内容
    store.close()

    raw = versions_bytes(tmp_path)
    assert len(raw) == ROWS_DEL, f"回滚那一笔的登记行不许留下来，实际 {len(raw)} B"
    code, seq, start_row, n_rows = REC.unpack(raw)
    assert (code, seq, start_row, n_rows) == (mm.KIND_CODE["question"], 1, 0, 1)
    assert tsv_lines(tmp_path) == [f"question\t{mm._sort_key(9001)}\t0\t1\t1"], (
        "回滚那一笔的行号/版本都不许出现在派生索引里")


def test_n_rows_is_the_width_not_the_last_row_id(tmp_path):
    """`n_rows` 是**区间宽度**：同一笔里同 key 连写两次 ⇒ 一条记录、`n_rows == 2`（N3）。

    写成"末行号"（`start_row + n_rows - 1`）时这里会得到 `1`，而**没有任何用例会红**：
    `Σ n_rows` 的对拍是 T-e 的事，本 Task 里没有任何东西读这个列的宽度语义。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "一"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "二"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
    ])
    store.close()

    raw = versions_bytes(tmp_path)
    assert len(raw) == ROWS_DEL, (
        f"同一 key 的两次写（行号 0、1 相邻）必须合并成**一条**记录，实际 {len(raw)} B")
    code, seq, start_row, n_rows = REC.unpack(raw)
    assert (code, seq, start_row, n_rows) == (mm.KIND_CODE["question"], 1, 0, 2), (
        "`n_rows` 是宽度（2），不是末行号（1）")
    assert tsv_lines(tmp_path) == [f"question\t{mm._sort_key(9001)}\t0\t2\t1"], (
        "`versions-by-key.tsv` 那一行的 `n_rows` 同样是宽度")


def test_put_row_registers_exactly_one_version_record(tmp_path):
    """`put_row`（`_write_row_only`）**也要**登记版本行：写一行 ⇒ 恰一条记录、码/区间都对。

    为什么必须独立钉住：批 vs 逐条那条用例两边**都走 `put_row`**（`RowOp` 对 `put_row`）
    ⇒ 把 `_write_row_only` 里那一行删掉，两边一起少，区间序列 / `Σ n_rows` / `lengths`
    全等，那条用例**照绿**。这里只写一行，"少了就一条都没有"是可观测的。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("question", 9001), {"src_id": 9001, "title": "没有文本"})
    store.close()

    raw = versions_bytes(tmp_path)
    assert len(raw) == ROWS_DEL, f"`put_row` 必须登记**恰一条**版本行，实际 {len(raw)} B"
    code, seq, start_row, n_rows = REC.unpack(raw)
    assert (code, seq, start_row, n_rows) == (mm.KIND_CODE["question"], 1, 0, 1)
    assert tsv_lines(tmp_path) == [f"question\t{mm._sort_key(9001)}\t0\t1\t1"]


def test_the_merge_rule_needs_all_four_conditions(tmp_path):
    """合并要**四条同时**成立；这里让每条都**单独可杀**（N2）。

    端到端只能杀"同 kind"与"同 key"两条：
    - **同 seq**：一笔事务里所有登记共用一个 `_pending_seq`，而登记表在每次提交/回滚时
      清空 ⇒ 同一个列表里**不可能**出现两个不同的 seq；
    - **行号接上**：同一 kind 的行号在段内连续分配、登记与追加一一对应 ⇒ "同 kind + 同 key
      + 同 seq"时行号**必然**接上（`start_row + n_rows` 恰好是下一次追加的号）。

    这两条错法在端到端夹具上是**不可观测的**（删掉也不红——审查点名的 N2）。所以这里直接
    喂 `_register_version()` 的 `seq` / 行号（`seq` 是 N6 给迁移留的正式参数），让四条
    各自成为判据。

    ⚠️ 本用例**驱动私有方法**是刻意的：它判的是"登记表的合并规则"，不是某个公开入口的
    端到端行为；公开入口那两条（同 kind / 同 key）另有端到端用例。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    question = EntityKey("question", 9001)

    def merged(*registrations):
        store._pending_versions.clear()
        for key, row_id, seq in registrations:
            store._register_version(key, row_id, seq=seq)
        return [(item.kind, item.seq, item.start_row, item.n_rows)
                for item in store._pending_versions]

    try:
        # 基线：四条全成立 ⇒ 合并成一条 2 宽区间
        assert merged((question, 0, 7), (question, 1, 7)) == [("question", 7, 0, 2)]
        # ① 同 seq 不成立（行号接上、同 kind 同 key）
        assert merged((question, 0, 7), (question, 1, 8)) == [
            ("question", 7, 0, 1), ("question", 8, 1, 1)], "跨 seq 绝不合并"
        # ② 行号不接（同 kind 同 key 同 seq）
        assert merged((question, 0, 7), (question, 2, 7)) == [
            ("question", 7, 0, 1), ("question", 7, 2, 1)], "行号不连续绝不合并"
        # ③ 同 kind 不成立（行号接上、同 seq、**同 src_id**：两个 5 号实体）
        assert merged((EntityKey("answer", 5), 0, 7), (EntityKey("question", 5), 1, 7)) == [
            ("answer", 7, 0, 1), ("question", 7, 1, 1)], "跨 kind 绝不合并"
        # ④ 同 key 不成立（同 kind、行号接上、同 seq）
        assert merged((question, 0, 7), (EntityKey("question", 9002), 1, 7)) == [
            ("question", 7, 0, 1), ("question", 7, 1, 1)], "跨 key 绝不合并"
    finally:
        store._pending_versions.clear()
        store.close()


def test_register_accepts_an_explicit_seq_for_the_migration_baseline(tmp_path):
    """迁移要写 `seq = 0` 的基线行（spec-1 §6.2）⇒ 登记 API 必须能接受**显式 seq**（N6）。

    只读 `_pending_seq` 的实现没法在没有事务时登记基线行（迁移是**离线**写：每个有行段的
    kind 一行、覆盖全部回填行）。这里钉三件事：显式号原样进登记表并**落进 17 B 记录**、
    不给号且没有事务时**当场报错**（不悄悄用 0）、负数当场拒。

    ⚠️ **这不是迁移规范，只是写入口的演示**：本用例为了让"显式号真的落进 17 B 记录"可观测，
    走了 `_commit_atomically()`，于是提交点会推到 `head = 1 / next_seq = 2` 而记录是
    `seq = 0`。`seq = 0` 与 `head` / `commits.log` 怎么对拍是 **spec-6 迁移那一笔**的事
    （D-09），本 Task **不**去实现迁移对齐。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        store._register_version(EntityKey("question", 9001), 0, seq=0)
        assert [(item.seq, item.start_row, item.n_rows)
                for item in store._pending_versions] == [(0, 0, 1)]

        with pytest.raises(RuntimeError, match="没有正在飞的写事务"):
            store._register_version(EntityKey("question", 9002), 1)
        with pytest.raises(ValueError, match="不能是负数"):
            store._register_version(EntityKey("question", 9002), 1, seq=-1)

        # 显式号真的落进记录（走完整的提交路径：`_before_commit()` → 提交点）
        store._before_commit(False)
        store._commit_atomically()
        records = store.version_records()
        assert [(record.kind, record.seq, record.start_row, record.n_rows)
                for record in records] == [("question", 0, 0, 1)]
        assert REC.unpack(versions_bytes(tmp_path))[1] == 0
    finally:
        store.close()

    # **T-e 之后这一笔也写了 `commits.log` 那一行**（`_before_commit()` 是所有写入口的
    # 汇合点）。它带的是**这一笔真正用掉的那个号**（= 新的 `head`），所以**重开必须成功**：
    # 若时间戳写的是别的号，`max(seq) != head` 会让下一次开库直接 `Corrupt`
    # （spec-1 §6.3 判据 5）——"本模块写出的库必须能重开"这句话在这一格上也就破了。
    # ⚠️ `seq = 0` 那条版本记录与 `head` 的对拍仍归 **spec-6 / D-09**（见上面的 docstring）。
    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.head == 1
        assert again.committed_at(1) is not None, (
            "这一笔的入库时间没落进 commits.log（或写成了错的号）")
    finally:
        again.close()


def test_reads_mid_transaction_do_not_see_uncommitted_version_rows(tmp_path):
    """一个事务在飞时，读侧只看得见**提交点那一段**（版本账也一样）。

    这条钉的是两份读器的切口：`_read_version_log(committed_size=…)` 与
    `_committed_version_index_lines()`（后者复用 `_committed_lines`）。不看这道切口的话，
    "提交点说了算"在版本账上就破了——本批已写、还没提交的版本行会从读侧看得见。
    做成"重新载入一次"是因为缓存里存的是**事务前**的那份，不重读就测不到切片。

    ⚠️ **第一笔必须是不写行的提交（纯边）**：那之后 `lengths` 里**没有** `versions.log`
    这个键，`_load_versions()` 取默认值的那一格才被真正压到。先做一笔有行的提交再测，
    键就在了、切片本来就生效 ⇒ 对"默认值写成 `None`（= 读整份文件）"那个错实现是**空转**
    （M5 的现场：`version_records()` 返回 1 条未提交记录，而 `version_index_size()` 是 0）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_edge("follow", "a" * 32, "b" * 32)      # 纯边提交：不碰版本账
    assert (len(store.version_records()), store.version_index_size()) == (0, 0)

    store._begin()
    try:
        store._write_entity(EntityKey("question", 9002),
                            {"src_id": 9002, "title": "没提交的"}, [0.2, 0.3, 0.4, 0.5], None)
        store._before_commit(False)          # 版本账的字节已经落到盘上（提交点还没换）
        assert versions_bytes(tmp_path) != b"", "夹具前提：字节真的写下去了"
        store._load_versions()               # 强制回盘重读
        assert len(store.version_records()) == 0, "没提交的版本行不许从读侧看得见（M5）"
        assert store.version_index_size() == 0, "派生索引同样只读提交点那一段"
    finally:
        store._rollback()
    assert len(store.version_records()) == 0, "回滚之后仍然一条都没有"
    store.close()


def test_a_commit_refuses_to_mix_two_seqs_in_one_run(tmp_path):
    """一笔提交里**不许混两个 `seq`**（迁移基线 `seq = 0` 也一样）。

    写侧把整笔当一个有序 run（本笔若干行一起排序），而 `rebuild_version_index()` 按
    "**相邻同 seq**"切 run。混两个 `seq` 时两种切法给出不同顺序（实测：同一笔先 `seq=0`
    （行号 0）再 `seq=1`（行号 1），增量 tsv 先 9001、重建先 9002）⇒ `rebuilt != first`
    而且**不报错**。所以写侧在**写任何字节之前**就拒。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        store._register_version(EntityKey("question", 9001), 0, seq=0)
        store._register_version(EntityKey("question", 9002), 1, seq=1)
        with pytest.raises(ValueError, match="两个不同的 seq"):
            store._before_commit(False)
        assert versions_bytes(tmp_path) == b"", "拒之前一个字节都不许写进版本账"
    finally:
        store._pending_versions.clear()
        store.close()


def test_version_records_return_the_kind_name_not_the_code(tmp_path):
    """只读口按**名字**报 `kind`（不是 `BQII` 里的 u8 码），按文件顺序，且**本进程可见**。

    名字写死在这一条里：T-f 的区间反查按名字用，一个返回 u8 码的实现会让
    `kind == "question"` 恒假——而那种假不会报错，只会让 `HISTORY` 查不到。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    make_question(store, 9002)
    records = store.version_records()               # **同一进程里刚提交的也要看得见**
    assert len(records) == 2, f"按文件顺序两条，实际 {records}"
    assert [record.kind for record in records] == ["question", "question"]
    assert all(isinstance(record.kind, str) for record in records), (
        "`kind` 是名字（`BQII` 里的 u8 码是**字节契约**，只读口回答的是「哪一种实体」）")
    assert [(record.seq, record.start_row, record.n_rows) for record in records] == [
        (1, 0, 1), (2, 1, 1)]
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.version_records() == records, "重开之后同一份记录（同一顺序、同一切法）"
    finally:
        again.close()


# ================================================================ versions-by-key.tsv（有序 run）

def test_versions_by_key_is_written_sorted_within_the_run(tmp_path):
    """spec-1 §6.2 第 3 条：**每次提交追加一个有序 run**（按前两列 = `(kind, _sort_key(src_id))`）。

    ⚠️ 它**不是**"整文件有序"——H19 要求追加式有序 run，所以只保证**本次写入的那一段**有序。
    红的样子：整段按插入顺序写（乱序），或按 `src_id` 的**字典序**写（`_sort_key` 是保序编码，
    两者在数字 id 上分叉：`"10" < "9"`）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    # ⚠️ **必须一次 `put_many`、kind 交错、且同一 kind 内 id 逆序**：
    #   v1 写成"三次 put" ⇒ 每次 run 只有 1 行，而 9→0019、10→00210、100→003100
    #   **插入序恰好就是排序序** ⇒ 不排序的实现照样过（**空转判据**，charter §9-2）。
    store.put_many([
        mm.PutOp(EntityKey("question", 100), row={"src_id": 100, "title": "q100"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 5), row={"src_id": 5, "body_text": "a5"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9), row={"src_id": 9, "title": "q9"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    lines = tsv_lines(tmp_path)
    assert len(lines) == 3, f"一次批提交应写 3 个区间，实际 {lines}"
    # 按**前两列**（kind, _sort_key(src_id)）有序 —— 用字符串比较就是这条判据本身
    pairs = [tuple(line.split("\t")[:2]) for line in lines]
    assert pairs == sorted(pairs), f"本次 run 必须按 (kind, _sort_key) 有序：{pairs}"
    assert [p[0] for p in pairs] == ["answer", "question", "question"]
    # 同一 kind 内：9 排在 100 之前（保序编码，不是字典序）
    q = [p[1] for p in pairs if p[0] == "question"]
    assert q == [mm._sort_key(9), mm._sort_key(100)], f"同一 kind 内必须按 _sort_key 升序：{q}"


def test_two_ranges_of_the_same_key_are_ordered_and_counted_as_one_key(tmp_path):
    """同一 `(kind, src_id)` 两个区间：**按 `start_row` 再排一次**，但索引条目数只算 1。

    排序键只写 `(kind, _sort_key(src_id))` 时，顺序要靠"注册顺序恰好也是行号顺序"这个
    巧合撑着——那是**等价于没写**的判据（charter §9 原则 2）。这里把 `start_row` 钉进
    排序键；同时钉住 `version_index_size()` 的口径是**`(kind, key)` 的条目数**，
    不是区间数、更不是字节数（名字很容易被读成"字节数"）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "一"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 5), row={"src_id": 5, "body_text": "夹在中间"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "二"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    sizes = store.version_index_size()
    store.close()

    lines = tsv_lines(tmp_path)
    assert len(lines) == 3
    starts = [int(line.split("\t")[2]) for line in lines if line.startswith("question")]
    assert starts == [0, 1], f"同一 key 的两个区间按 start_row 升序：{lines}"
    assert sizes == 2, (
        f"索引条目数是 (kind, key) 的个数（answer:5 与 question:9001），不是区间数 3：{sizes}")


def test_a_last_line_without_a_newline_is_dropped_not_an_error(tmp_path):
    """spec-1 §6.2 第 3 条：末行无 `\\n` ⇒ **丢掉该行**（不报错）。

    ⚠️ 这条规则只在**盘上比提交点短**（`size < want`：提交过的字节丢了）那一格可达。
    两件容易混起来的事在这里分开：

    - **提交长度落在行中间**（`size == want` 或 `size > want`）⇒ **`Corrupt`**
      （`test_a_commit_length_which_equals_the_file_and_ends_mid_line_is_refused` 与
      `test_a_commit_length_falling_inside_a_line_is_refused`）。正常写入是"整行追加 +
      写完整才 `_note` + 再换提交点"，崩溃留下的是**未提交的尾巴**（`size > want`）⇒
      一个落在行中间的**已提交**长度只能来自提交点被改坏。
    - **盘上比提交点短**（这一条）⇒ 已提交那一段仍可能以半行收尾，那时**丢掉末行、
      不报错**——丢的是一行**派生索引**，可由 `versions.log` 重建。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / VERSIONS_BY_KEY
    half = b"question\t0000009\t0\t1"                # 半行、无换行（20 B）
    raw = path.read_bytes()
    path.write_bytes(raw + half)
    # 提交长度**比盘上长** ⇒ 这一格是"盘上比提交点短"（`recovered_short`），不是
    # "提交长度落在行中间"（那一格由上面两条用例钉成 `Corrupt`）。
    retarget(tmp_path, VERSIONS_BY_KEY, len(raw) + len(half) + 5)

    opened = mm.MultiModelStore(tmp_path, embedding=None)     # 不许抛
    try:
        assert VERSIONS_BY_KEY in dict(opened.recovered_short), (
            "夹具前提：这一格必须真的是『盘上比提交点短』")
        assert opened.version_index_size() == 1, "半行必须被丢掉，其余照旧"
    finally:
        opened.close()


def test_a_commit_length_which_equals_the_file_and_ends_mid_line_is_refused(tmp_path):
    """提交长度**恰好等于文件长度**、却落在行中间 ⇒ `Corrupt`（**不许静默收下半行**）。

    这一格原来只看 `size > want` ⇒ `size == want` 不校验：半行被静默收下（读侧还照旧
    丢掉它，看起来"没事"），**下一次提交把新行接在半行后面**（实测
    `question\\t0000009\\t0\\t1question\\t0049002\\t1\\t1\\t2`）⇒ 再下一次开库报
    "不是 5 段（实际 8 段）"，把病因诊断成"列数不对"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / VERSIONS_BY_KEY
    half = b"question\t0000009\t0\t1"
    raw = path.read_bytes()
    path.write_bytes(raw + half)
    retarget(tmp_path, VERSIONS_BY_KEY, len(raw) + len(half))   # == 文件大小，且落在行中间

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    message = str(caught.value)
    assert "CORRUPT" in message
    assert VERSIONS_BY_KEY in message
    assert "落在行中间" in message, f"报错必须说清是『提交长度落在行中间』：{message}"


def test_a_commit_length_falling_inside_a_line_is_refused(tmp_path):
    """`size > want` 且 `lengths` 落在行中间 ⇒ `Corrupt`：**截到 `lengths`**，`\\n` 只作校验。

    按"最后一个 `\\n`"截（spec-1 §6.2 第 3 条的原文）会**保留提交点之外的行**，
    与同节第 2 条、§3.2 以及 `DECISIONS` D-29 / D-32 的裁定打架：读取入口只有提交点。
    落在行中间时两条路都错 ⇒ 只能报错。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / VERSIONS_BY_KEY
    raw = path.read_bytes()
    path.write_bytes(raw + b"question\t0000009\t0\t1")
    retarget(tmp_path, VERSIONS_BY_KEY, len(raw) + 5)          # 落在"quest|ion"中间

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "CORRUPT" in str(caught.value)
    assert VERSIONS_BY_KEY in str(caught.value)


@pytest.mark.parametrize("character", ["\t", "\n"])
def test_an_id_whose_index_key_contains_a_control_character_is_refused(character, tmp_path):
    """id 里的控制字符**挡在写侧**（否则整库下一次开库打不开，而且误诊）。

    `EntityKey("user", "a\\tb")` 是**合法身份**（hex 空间只要求非空串），可它写进 TSV 会让
    一行多出一段（`\\n` 则是多出一行）⇒ 下次开库 `CORRUPT ... 6 段`、**整库打不开**，
    而且报错说的是"列数不对"，病因（某个 id 带了控制字符）被埋掉。
    所以写侧就拒，并且**点名是哪个 id**；一个字节都不许留下来。
    """
    src_id = f"a{character}b"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    with pytest.raises(ValueError) as caught:
        store.put_row(EntityKey("user", src_id), {"name": "A"})
    message = str(caught.value)
    assert repr(src_id) in message, f"报错必须点名那个 id（{src_id!r}）：{message}"
    assert VERSIONS_BY_KEY in message
    assert store.orphan_tail_bytes() == 0, "写侧拒绝之后不许留下没提交的字节"
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)      # 库照旧开得起来
    try:
        assert again.version_records() == ()
        assert again.version_index_size() == 0
        assert again.get_row(EntityKey("user", src_id)) is None
    finally:
        again.close()


def test_a_line_with_the_wrong_number_of_columns_is_refused(tmp_path):
    """`\\t` 切出来不是 5 段 ⇒ `Corrupt`（派生索引读不懂就是损坏，不猜）。

    同时钉住**下一步**（M3）：消息里必须指向"重建/还原"，而不是只说"文件坏了"——
    修它的字节没有意义，它是派生索引。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / VERSIONS_BY_KEY
    bad = b"question\t0000009001\t0\t1\n"            # 少一列（没有 seq）
    assert len(bad.split(b"\t")) == 4
    path.write_bytes(bad)
    retarget(tmp_path, VERSIONS_BY_KEY, len(bad))

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    message = str(caught.value)
    assert "CORRUPT" in message
    assert "rebuild_version_index" in message, (
        f"报错必须给下一步（从 versions.log + 行段重建），而不是只说『文件坏了』：{message}")


def test_the_key_index_can_be_rebuilt_from_the_log_and_the_row_segments(tmp_path):
    """spec-1 §6.2 第 3 条「**重建**」：同一条 `versions.log` + 行段 ⇒ TSV 两次重建**字节相同**。

    这是它敢用文本行的唯一理由（spec 原话）。红的样子：重建时依赖了 TSV 自己。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    for src in (9001, 9002, 9003):
        make_question(store, src)
    store.put_many([                                   # 一个"提交序 ≠ key 序"的 run
        mm.PutOp(EntityKey("question", 9009), row={"src_id": 9009, "title": "z"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 7), row={"src_id": 7, "body_text": "a"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9004), row={"src_id": 9004, "title": "y"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    first = (tmp_path / VERSIONS_BY_KEY).read_bytes()
    # **先把现成的 TSV 删掉**：不删的话，"直接抄一遍现成文件"的实现也能过
    #   ⇒ 那是一条永远抓不到"来源错"的弱判据（charter §9 原则 2）。
    (tmp_path / VERSIONS_BY_KEY).unlink()
    rebuilt = mm.MultiModelStore.rebuild_version_index(tmp_path)   # 只读 versions.log + 行段
    assert rebuilt == first
    assert not (tmp_path / VERSIONS_BY_KEY).exists(), (
        "重建只返回字节、**不落盘**：落盘是修库的动作，不在这个只读口里")


def test_rebuild_refuses_an_id_whose_key_contains_a_control_character(tmp_path):
    """**重建这条路也走同一个拒绝**（N5）：否则"删掉 TSV 从 log 重建"这个逃生口会写出同样的坏行。

    写路径已经挡住控制字符（`_version_index_key`），所以这里手工造一个"行段里有那种 id +
    `versions.log` 里有它的区间"的库——正是 T-c 之前就可能存在的形状。逃生口自己写出坏行
    的话，"重建"就从解药变成同一个病。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_row(EntityKey("question", 9001), {"src_id": 9001, "title": "t"})
    store.close()

    # 手造 `user.rows` 的第 0 行（载荷里带一个制表符）——写路径现在拒绝，只能自己拼。
    payload = json.dumps({"src_id": "a\tb", "name": "A"}, ensure_ascii=False).encode("utf-8")
    (tmp_path / "user.rows").write_bytes(struct.pack("<I", len(payload)) + payload)
    # `versions.log` 里补一条 `user` 的区间（重建读整份文件，不看提交点）
    with open(tmp_path / VERSIONS, "ab") as handle:
        handle.write(REC.pack(mm.KIND_CODE["user"], 1, 0, 1))

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore.rebuild_version_index(tmp_path)
    message = str(caught.value)
    assert repr("a\tb") in message, f"报错必须点名那个 id：{message}"
    assert "控制字符" in message
