# 线 6 / plan-1：时态一致性（spec-1 的落地）—— `seq` / 墓碑 / `AS OF` / `HISTORY`

> **执行方式**：本计划由主控撰写，**执行交给 subagent，一个 Task 一个**。
> 每步必须有**能红的行为判据**（charter §9 五原则），不许写成报告句。

**Goal:** 把 `seq` 从一个"没有的坐标"变成**唯一的时间轴**：一次提交一个 `seq`、墓碑带 `seq`、向量带 `(born, dead)`、`AS OF` 与 `HISTORY` 成对交付，并让"删了会复活"和"改了两行活行"这两种病在机械上不可能发生。

**Spec（权威）:** `docs/superpowers/specs/2026-10-24-sentidb-temporality.md`（spec-1）
**上位补充:** `docs/superpowers/specs/2026-10-25-sentidb-roles-and-workspace.md`（角色 / 权限 / 工作区）
**裁定登记:** `DECISIONS.md`（**D-01 … D-30**；**冲突时以 DECISIONS 为准**，尤其 D-10 / D-15 / D-17 / D-19 / D-20 / D-27 / D-28）

> ⚠️ **本文件里 `D-1` / `D-2` 指的是 spec-1 §2.2 的两条**（`seq` 是提交号 / `seq=0` 留给迁移基线），
> **不是** `DECISIONS.md` 的 `D-01` / `D-02`。写代码或找判据时别混。

---

## 执行基线

| | |
|---|---|
| 分支 / HEAD | `master` @ **`5b2c597`**（文档已提交） |
| 工作树 | **唯一未跟踪项 = 本计划文件**；**另有一笔未提交的 `M DECISIONS.md`**（D-28 / D-29 / D-30 那一笔）——**它不是干扰项，别提交、别还原**，每个 Task 的四查③ 白名单里都必须含它。（`?? docs/superpowers/plans/2026-10-25-sentidb-temporality.md`）。每个 Task 的"提交前四查"里，这一项**不计入**脏树 |
| 测试 | `python -m pytest -q` → **`2163 passed, 1 deselected`**（约 235 s）；收集 `2163/2164`。⚠️ **这是撰写时的基线**：本计划各 Task 的 `Expected` 一律记「当时基线 + 实测净增」，**绝对条数作废**（见文末 X1） |
| 标准 | **"比上一步只多不少"**：既有用例**一条不删、不放宽**；确需改写的，逐个列出并说明理由 |
| 变异守卫 | `tests/test_mutation_anchors.py` 对 **36 个** `mutation_*.py` 跑 `--check`，`NO_CHECK_YET` 必须保持空。**变异脚本自带"工作树必须干净"的闸门** ⇒ 变异测量一律放在**提交之后** |
| 文档引用守卫 | `python scripts/check_doc_references.py` 必须 `悬空 0` |
| `src/` 铁律 | 不许出现 `MUT`、不许 import `scripts/` |

## Task 序（carryover §8 的骨架，**不许自行调整**；D-09 已把 T-m 移出本计划）

| 批 | Task | 内容 | 依赖 |
|---|---|---|---|
| ① | **T-a** | `vectors.ids` 记录字段集 + `born_seq`；**顺带落提交点的两个 `seq` 读数 `next_seq` / `head`**（见「实施中发现的问题」#1、D-28） | — |
| ① | T-b | `_DEL v2`（两族 4 B 头）+ 墓碑写点挪到提交前 + `delete_many` 补 `_begin`/`try` + `_pause_after_flip` | T-a |
| ① | T-c | `versions.log`（17 B `<BQII` + `KIND_CODE`）+ `versions-by-key.tsv` | T-a |
| ① | T-d | `vector_dead.log`（20 B `<IQQ`）+ 删 `commit.json.vector_dead` | T-a |
| ① | T-e | **`commit_format 2` 翻版**（spec-1 §3.2 的六件事在此**一次做完**）+ `committed_rows` / `source_commit_seq` 两键 + `Σ n_rows` 对拍 | T-a, T-c |
| ② | T-f | 行级 `born`/`dead` 取值（`versions.log` 区间反查 + `_DEL v2`） | T-b, T-c |
| ② | T-g | `read_raw` + 引擎层 `read_at(seq)` + `head` / `s=0` 语义 | T-f, T-e |
| ② | T-h | `read_committed` / `read_uncommitted` + `uncommitted_rows` | T-e |
| ③ | T-i | `mm-history` + 四字段 + 演示库夹具 | T-c, T-g |
| ④ | T-j | `DataDirLock` 三点接线 + 四条失效模式 | — |
| ④ | T-k | `snapshot` + `recover="report"` 形参 | T-j |
| ④ | T-l | 索引前缀压缩（19 棵） | — |

> **D-19（提交粒度）**：① 批 **5 个提交**，但 **T-b 与 T-d 各自不可再拆**——拆开 T-b ⇒ 中间提交里 `.del` 已在 `lengths` 而 `_note` 还没接上 ⇒ `_recover` 按 `want=0` 把它截成 0 字节 ⇒ 既有"墓碑跨重开"用例当场全红；拆开 T-d ⇒ 中间态向量死行无处可查。
>
> **`commit_format` 的翻版排在 T-e**（不是 T-a）：spec-1 §3.2 明写"六件事**一次做完**"，而 `①.del 进 lengths`、`②committed_rows`、`⑤边墓碑` 分别落在 T-b / T-e / T-b。T-a 若先把版本号翻成 2，盘上会出现"**自称 v2、但缺 v2 契约**"的库。所以 T-a 只加两个 `seq` 读数与 `born_seq`，**版本号仍留 1**。

## 判据原则（charter §9，逐条落到每个 Task）

1. **期望值来自别处**：能引 `spec:§` 就引；能"从数据现算"就写算式；都不行 ⇒ **`BLOCKED`**，不编数字。
2. **能先红**：每个 Step 先在**未实现**的树上跑一次，把 `FAIL` 的具体形态贴进计划。"永远不能红"的判据等于没有。
3. **口径齐全**：数字带日期、数据、方法；"两个数比大小"必须写清两边各是哪个量。
4. **不依赖网络**：cookie 随时会死（charter §9-4）。
5. **守卫不许破**：变异锚点、文档引用、CLI 六处清单、`src/` 不许 import `scripts/`、不许 `MUT`。

## 文件结构（① 批）

**新增**

| 文件 | 职责 |
|---|---|
| `tests/test_vector_ids.py` | `vectors.ids` 的记录契约、`born_seq`、v0 拒绝（T-a） |
| `tests/test_versions_log.py` | `versions.log` 与 `versions-by-key.tsv`（T-c） |
| `tests/test_vector_dead_log.py` | `vector_dead.log`（T-d） |
| `tests/test_commit_point.py` | `commit.json` 的键集与翻版（T-e） |

**修改**

| 文件 | 改什么 | 谁 |
|---|---|---|
| `src/sentidb/multimodel.py` | `_Committed` 加 `next_seq` / `head`；`_begin` 定 `_pending_seq`；`_append_vector` 写 `born_seq`；`_commit_atomically` 前移两键；`_load_commit` 的 v0 分界；新增 `_check_vector_ids` 及其**调用点**；两个只读口 `next_seq` / `head` | T-a |
| `src/sentidb/storage/row_segment.py` | `_DEL` → `<IQ` + 4 B 头；`_load_tombstones` 去掉两处 lenient | T-b |
| `src/sentidb/storage/graph_segment.py` | 同上（`b"SDB\x01"` + `<I`） | T-b |
| `tests/test_unified_commit.py` | 改写 2 条（`test_a_store_without_a_commit_point_is_taken_at_face_value`、注入无 `born_seq` 的 ids 那条） | T-a |
| `tests/test_batch_commit.py` | 改写 1 条（`test_the_batch_reads_and_writes_are_the_same_as_one_by_one`） | T-a |
| `scripts/mutation_line5_task9_unified_commit.py` | **不动**（`_Committed` 的构造点与 `format_version` 那行都保持原样；见「变异锚点」） | — |

---

## Task T-a: `vectors.ids` 的记录字段集 —— 加 `born_seq`，并把"没有 `commit.json` 的老库"从"认账"改成"拒绝"

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_vector_ids.py`（新）、`tests/test_unified_commit.py`（改写 2 条）、`tests/test_batch_commit.py`（改写 1 条）

**spec 裁定承接：** spec-1 §4.2（**每行的完整字段集**，`born_seq` 为**必有**键；判据 2 / 判据 4）、spec-1 §3.2 ②c（`head` 的定义与"不许用 `next_seq-1` 推"）、spec-1 §3.4（**旧库拒绝静默打开**）、`DECISIONS` **D-10**（无 `commit.json` 的老库 = v0 ⇒ `UNSUPPORTED_FORMAT`，**不许**把缺 `born_seq` 当 `0`）、**D-28**（`next_seq` / `head` 归 T-a）

**为什么先做这个**：`born_seq` 是每一行向量自带的坐标，而 `vectors.ids` 今天每行只有 `{"kind", "src_id"}`（实测 `build/mm_real_v3/mm/vectors.ids` 首行）。加一个**必有**键之后，"老库怎么办"必须当场定——否则 T-f 会拿一个常量 `0` 当坐标，让 `AS OF 0 == 默认读` **恒真**（D-10 的理由正是这条）。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_vector_ids.py
"""`vectors.ids` 的记录契约：`born_seq` 是**必有**键；没有提交点的库必须被拒绝。

判据来源：
* spec-1 §4.2 —— 每行 `{kind, src_id, n?, born_seq, vector_text_sha256?, truncated?}`；
  `born_seq` **必有**，另两个可选键由 spec-5 写；
* spec-1 §4.2 判据 2 —— `born_seq <= head`，且**非降**；
* spec-1 §4.2 判据 4 —— **一段字节里不许出现两个版本的键名**；
* spec-1 §3.4 + D-10 —— 没有 `commit.json` 的库 = **v0** ⇒ `UNSUPPORTED_FORMAT` + 重建命令。

**这一组用例的价值在"老库"那三条**：新库上写 `born_seq` 是最容易的一半；
难的是"读到没有 `born_seq` 的行时**不许猜**"——猜成 0 会让 `AS OF 0 == 默认读` 假绿。
"""
import json

import pytest

from sentidb.identity import EntityKey
from sentidb.multimodel import VECTOR_IDS, MultiModelStore

DIM = 4
KEY = EntityKey("question", 9001)


def rows_of(root):
    """盘上 `vectors.ids` 的每一行（原文）。"""
    text = (root / VECTOR_IDS).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line]


def put_one(store, src_id=9001):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": "t"}, vector=[0.1, 0.2, 0.3, 0.4])


def test_a_new_vector_row_carries_born_seq(tmp_path):
    """**核心判据**：新写的一行向量带 `born_seq`，且等于写它的那一次提交的 `seq`。"""
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
        head = store.head
    finally:
        store.close()

    rows = rows_of(tmp_path)
    assert len(rows) == 1
    assert {"kind", "src_id", "born_seq"} <= set(rows[0])
    assert rows[0]["born_seq"] == head == 1     # 第一笔提交 ⇒ seq = 1（spec-1 §2.2 D-2）


def test_born_seq_is_non_decreasing_and_within_head(tmp_path):
    """spec-1 §4.2 判据 2：**非降** + `born_seq <= head`。

    错实现会在两处露馅：① 用 `len(ids)` 当 seq（第二条之后全错）；
    ② 从 0 起算（`seq = 0` 只留给迁移基线）。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        for i, src in enumerate((9001, 9002, 9003)):
            put_one(store, src)
        head = store.head
    finally:
        store.close()

    seqs = [row["born_seq"] for row in rows_of(tmp_path)]
    assert seqs == sorted(seqs), f"born_seq 必须非降，实际 {seqs}"
    assert all(1 <= seq <= head for seq in seqs), f"born_seq 越界：{seqs} vs head={head}"


def test_next_seq_and_head_survive_reopen(tmp_path):
    """两个 `seq` 读数必须**随指针翻**，否则重开之后号会重发（同一 `seq` 写两批行）。

    ⚠️ 这是**唯一**允许直接读 `commit.json` 的用例：判据本身就是"这两个键在提交点里"。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert payload["next_seq"] == 2, f"提交点里该记下一个号，实际 {payload.get('next_seq')!r}"
    assert payload["head"] == 1

    again = MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.next_seq == 2 and again.head == 1
        put_one(again, 9002)
        assert again.head == 2
    finally:
        again.close()
    assert [row["born_seq"] for row in rows_of(tmp_path)] == [1, 2]


def test_an_empty_directory_can_still_be_created(tmp_path):
    """**v0 判据不许把建库堵死**：空目录必须照旧可构造、可 `create()`。

    `__init__` 在 `multimodel.py:750` **无条件**调 `_load_commit()`，而 `create()` 是
    **实例方法**（`:762`）⇒ 如果"没有 `commit.json` 就拒绝"是无条件的，**没有任何人
    能建出第一个库**。所以 v0 的分界是"**空目录 vs 有库痕迹却没有提交点**"。
    """
    store = MultiModelStore(tmp_path, embedding=None)     # 不许抛
    try:
        store.create()
        put_one(store)
    finally:
        store.close()
    assert (tmp_path / "commit.json").is_file()


def test_a_library_with_traces_but_no_commit_point_is_refused_as_v0(tmp_path):
    """**D-10 的判据**：有 `schema.json`（库痕迹）、但没有 `commit.json` ⇒ `UNSUPPORTED_FORMAT`。

    今天 `_load_commit`（`multimodel.py:1929-1947`）对这种库"一律认账"，
    所以这条现在是 `DID NOT RAISE` —— 那正是 Step 1 的红。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()
    (tmp_path / "commit.json").unlink()

    with pytest.raises(ValueError) as caught:
        MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text
    # 报错必须给出**具体命令**才能照做（见「实施中发现的问题」#3）
    assert "重建" in text


def test_an_ids_line_without_born_seq_is_refused_not_defaulted(tmp_path):
    """**半新半旧**：提交点是新的，但某一行 ids 没有 `born_seq` ⇒ 拒绝，**不许当 0**。

    防的是"为了兼容老库把缺的键读成 0"——那会让所有老向量都成了"版本化之前就有的"，
    于是 `AS OF 0 == 默认读` 恒真（spec-1 §4.2 判据 4 的同一类病）。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store)
    finally:
        store.close()

    path = tmp_path / VECTOR_IDS
    line = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    line.pop("born_seq")
    blob = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(blob)
    # ⚠️ **必须同步提交点里的长度**，否则 `_recover` 会把它截成半条 JSON，
    # 红在"不是合法 JSON"而不是"缺 born_seq"（红错地方 = 判据无效）。
    retarget(tmp_path, VECTOR_IDS, len(blob))

    with pytest.raises(ValueError) as caught:
        MultiModelStore(tmp_path, embedding=None)
    assert "born_seq" in str(caught.value)


def test_mixing_two_key_sets_in_one_segment_is_refused(tmp_path):
    """spec-1 §4.2 判据 4：**一段字节里不许出现两个版本的键名**。

    混着写会让"读侧按 `n is None` 判 1:1"静默走错分支。
    """
    store = MultiModelStore(tmp_path, embedding=None)
    try:
        store.create()
        put_one(store, 9001)
        put_one(store, 9002)
    finally:
        store.close()

    path = tmp_path / VECTOR_IDS
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
    rows[1]["n"] = 0                      # 只给第二行加 `n`
    blob = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    path.write_bytes(blob)
    retarget(tmp_path, VECTOR_IDS, len(blob))

    with pytest.raises(ValueError) as caught:
        MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "n" in text and ("键名" in text or "字段集" in text)


def retarget(root, name, size):
    """把 `commit.json` 里 `name` 的长度改成 `size`（照 `tests/test_unified_commit.py` 的 `_retarget` 写法）。

    为什么必须有它：`_recover` 按**提交点里的长度**截断（`multimodel.py:1969-1971`），
    只改盘上文件不同步长度 ⇒ 新写的字节会被截掉，用例红在一个无关原因上。
    """
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
```

**Run:**

```
python -m pytest -q tests/test_vector_ids.py
```

**Expected: FAIL**（8 条）

| 用例 | 现在的具体错法 |
|---|---|
| `…carries_born_seq` | `AssertionError: assert {'born_seq','kind','src_id'} <= {'kind','src_id'}` |
| `…non_decreasing_and_within_head` | `KeyError: 'born_seq'` |
| `…next_seq_and_head_survive_reopen` | `AttributeError: 'MultiModelStore' object has no attribute 'head'`（实测 `dir()` 里 seq 相关是空列表，`next_seq` / `head` / `committed_head` **一个都没有**） |
| `…empty_directory_can_still_be_created` | **今天是通过的**（空目录本来就能建）⇒ 它的价值是**回归守卫**：v0 判据写错时它会红 |
| `…traces_but_no_commit_point_is_refused_as_v0` | `Failed: DID NOT RAISE` |
| `…without_born_seq_is_refused_not_defaulted` | `Failed: DID NOT RAISE` |
| `…mixing_two_key_sets…` | `Failed: DID NOT RAISE` |

> ⚠️ **红要红对地方**：不要 import `SUPPORTED_COMMIT_FORMAT`（它**不存在**，见 Step 2 第 1 条）；`VECTOR_IDS` 是**既有**常量（`multimodel.py:253`），可以直接 import。若跑出 `ImportError`，说明常量名写错了。

### - [ ] **Step 2: 实现**

六处，都在 `src/sentidb/multimodel.py`：

1. **一个异常类**（新增，放在模块级）：
   ```python
   class UnsupportedFormat(ValueError):
       """库的格式版本不认识（或根本没有提交点）。"""
   ```
   ⚠️ **必须继承 `ValueError`**：既有用例 `tests/test_unified_commit.py` 断言的就是 `ValueError`，且仓库惯例是 `class QuerySyntaxError(ValueError)`（`querylang.py:70`）。消息里**保留**"格式版本不认识"这半句（变异体 M39 的杀手用例靠它 match），后面再挂 `UNSUPPORTED_FORMAT` 与重建命令。
2. **`_Committed`** 加 `next_seq: int = 1` 与 `head: int = 0`（**这两个默认值只服务内存里的空构造**）；`to_payload()` 写两个键；`from_payload()` 读它们，**`format_version` 已经是 2 时这两键必须有**（缺 ⇒ 报错）——`D-2` 说"已提交的 `seq` 永不重用"，而 `.get(..., 1)` 会把号发回 1，静默撞号。
   **两个只读口**：`MultiModelStore.next_seq` / `MultiModelStore.head`。**用例一律走它们**（唯一例外是"键在提交点里"那条断言，见 Step 1 的 `…survive_reopen`）。
3. **`_begin()`**：`self._pending_seq = self._committed.next_seq`（整笔提交共用一个号 —— spec-1 §2.2 D-1）。
4. **`_append_vector()`**：ids 行写成 `{"kind": …, "src_id": …, "born_seq": self._pending_seq}`。
5. **`_commit_atomically()`**：构造新 `_Committed` 时带 `next_seq=self._committed.next_seq + 1`、`head=self._committed.next_seq`。
6. **`_load_commit()` 的 v0 分界**（**这是最容易写错的一处**）：
   ```
   commit.json 不存在：
     ├─ 目录里没有任何库痕迹（无 schema.json、无 *.rows/*.edges/vectors.seg/vectors.ids/nodes.map）
     │    → 照旧：lengths = 全部 tracked 文件的实际大小（既有行为，**不改**）
     └─ 有痕迹 → raise UnsupportedFormat("… UNSUPPORTED_FORMAT … 重建命令 …")
   ```
   **为什么必须分界**：`__init__` 无条件走 `_load_commit()`，而 `create()` 是实例方法 ⇒ 无条件拒绝会让**建库不可达**（`tests/` 里 `MultiModelStore(` 105 处、`.create()` 53 处、生产入口 `loader.py:497-498`）。
7. **新增 `_check_vector_ids(rows)` 与它的调用点**：
   - 校验：每行必须有 `kind` / `src_id` / `born_seq`（缺 ⇒ 报错并**点名缺的键**）；`born_seq` 必须是**非负整数**（挡 `bool` 与负数，照 `_check_count` 的口径）；**键集全库一致**——`n` / `vector_text_sha256` / `truncated` 的有无在整段里要么全有要么全无，混着报错并提到"键名/字段集"。
   - **调用点（不能漏）**：`__init__` 里 `_recover()` **之后**、`_sync_providers()` **之前**，对 `self._committed_lines(VECTOR_IDS)` 调一次。
     ⚠️ **不许只把它挂在 `_committed_vector_ids()` 里**：那是惰性缓存，开库路径不读 ids（`_sync_providers` 只看 `vector_dead` / `vector_dim`），用例会永远 `DID NOT RAISE`。

**`COMMIT_FORMAT` 本 Task 不动**（仍是 `1`）：`commit_format 2` 的六件事分散在 T-b / T-e，spec-1 §3.2 要求"一次做完" ⇒ **翻版在 T-e**。这样既不用在 T-a 造出"自称 v2 却缺 v2 契约"的库，也不会提前打红 `tests/test_unified_commit.py:717`（`assert payload["format_version"] == 1`）。

### - [ ] **Step 3: 改三条既有用例（**已实测必红，逐条给理由**）**

| 文件:行 | 现在断言什么 | 为什么必红 | 怎么改 |
|---|---|---|---|
| `tests/test_unified_commit.py:782` `test_a_store_without_a_commit_point_is_taken_at_face_value` | 「没有提交点的库，盘上的字节**一律认账**」 | **D-10 把这条反过来了** | 改写成 `test_a_store_with_traces_but_no_commit_point_is_refused`：仍是"有痕迹没提交点"的夹具，断言 `UnsupportedFormat` + `UNSUPPORTED_FORMAT`；**另加**"空目录仍可构造"于同一文件（与 Step 1 的同名用例互补：那条测新建，这条测不回归） |
| `tests/test_unified_commit.py:891-916`（`:906` 注入 `{"kind","src_id"}` + `_retarget`） | 用"没有 `born_seq`"的 ids 行造别的场景 | 新校验在开库时抛 | 注入时补 `"born_seq": 1`（该用例要测的不是字段集） |
| `tests/test_batch_commit.py:665` `test_the_batch_reads_and_writes_are_the_same_as_one_by_one` | 批提交与逐条提交**逐字节相同** | 批提交 N 个实体共用**一个** `seq`，逐条是 N 个 `seq` ⇒ `vectors.ids` 的 `born_seq` 天然不同 | 把比较口径从"`vectors.ids` 逐字节"改成"**去掉 `born_seq` 之后逐字节** + `born_seq` 集合分别是 `{k}` 与 `{k…k+n-1}`"。**`lengths` 的比较保留**（长度应当相同） |

**Run:**

```
python -m pytest -q tests/test_vector_ids.py tests/test_unified_commit.py tests/test_batch_commit.py
```

**Expected:** 代码块里那 **7** 条 `passed`（新文件）；**再加 Step 3 指示的"空目录 vs 有痕迹无提交点"那 1 条** ⇒ 本文件合计 **8** 条。⚠️ 审查指出过：这里原写"`8 passed`"而代码块只有 7 个 `def test_` ⇒ 差的第 8 条**必须真的补**，不许靠计数凑。

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）——既有用例**改写 3 条、删除 0 条**，总数因此 **+8**。

> ⚠️ 若跑出别的数，先分辨是"新格式让某个夹具失效"（在本 Task 里改夹具）还是"真改坏了"（回退）。**不许**用放宽断言的方式让它绿。

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py tests/test_vector_ids.py tests/test_unified_commit.py tests/test_batch_commit.py
git commit -m "feat(temporality): vectors.ids 加 born_seq（必有键）+ next_seq/head 进提交点 + 有痕迹无提交点视为 v0"
```

**提交前四查**：① `python -m pytest -q` 全绿（**按基线 + 实测净增**；绝对条数一律作废，见 Z7）；② `python scripts/check_doc_references.py` 悬空 0；③ `git status --short` 只剩本 Task 的 4 个文件（本计划文件若仍未跟踪，不计）；④ 没有 `MUT`、没有 import `scripts/`。

### - [ ] **Step 5: 变异测量（**必须在提交之后**）**

> **为什么在提交之后**：变异脚本自带闸门——「这些文件在工作区里已经有未提交的改动，先提交再跑变异测量」（`scripts/mutation_line5_task9_unified_commit.py:590-594`）。放 Step 4 之前必然中止。

**本轮不新增入库的变异脚本**（`tests/test_mutation_anchors.py` 会 glob 任何 `mutation_*.py` 并要求 `--check`，新增一个就得同时交出 `--check`）。改用**一次性脚本**（放 `_scratch/`，被 `.gitignore` 的 `_*/` 覆盖），并在报告里贴读数。

| 变异 | 该被哪条用例杀 |
|---|---|
| `born_seq` 写成 `0` | `…carries_born_seq` |
| `born_seq` 写成 `len(ids)` | `…non_decreasing_and_within_head` |
| `next_seq` 只在内存里加、不写提交点 | `…next_seq_and_head_survive_reopen` |
| 缺 `born_seq` 时读成 `0` | `…without_born_seq_is_refused_not_defaulted` |
| v0 无条件拒绝（不分空目录） | `…empty_directory_can_still_be_created` |
| v0 照旧"认账" | `…traces_but_no_commit_point_is_refused_as_v0` |
| 键集混写不报错 | `…mixing_two_key_sets…` |

**反向 canary**（只加一句注释的"空变异"）必须**活下来**：它要是"死"了，说明判据有问题或工作区有未提交改动在假杀。

**必须重跑的既有变异体**：`scripts/mutation_line5_task9_unified_commit.py`（它锚 `_Committed` 的构造与 `if version != COMMIT_FORMAT:`；本 Task **没有**改那两行，但改了 `_Committed` 的**字段**）——

```
python scripts/mutation_line5_task9_unified_commit.py --check
python scripts/mutation_line5_task9_unified_commit.py
```

**Expected: `--check` 退 0；跑完的读数与改动前一致**（若某个 M 变的"杀手用例"正好是本 Task 改写的那 3 条之一，读数允许变化，但**必须逐条说明**）。

---

## Task T-b: `_DEL v2` + 墓碑写点挪到提交之前（**一笔提交，不可再拆**）

**Files:** `src/sentidb/storage/row_segment.py`（改）、`src/sentidb/storage/graph_segment.py`（改）、`src/sentidb/multimodel.py`（改）、**`src/sentidb/storage/segment_kind.py`（改：`Corrupt` 住在这里，**本 Task 造的第一个异常类**）**、`tests/test_vector_ids.py`（不动）、`tests/test_row_segment.py`（加）、`tests/test_edge_tombstones.py`（改 3 条）、`tests/test_delete_many.py`（加）、`tests/test_unified_commit.py`（加）、`scripts/mutation_line5_task5_multimodel.py`（改锚点）、`scripts/mutation_line5_task9_unified_commit.py`（改锚点）

**spec 裁定承接：** spec-1 §3.2（**`commit_format 2` 六件事**的 ①③④⑤⑥；`_DEL v2` 的字节契约表）、spec-1 §3.3（**必须报错**、删两处 lenient）、spec-1 §12-3（**复活判据**，注入点 = `_pause_after_flip`）、spec-3 §1.3（`delete_many` 补 `_begin`/`try`，**必须与 H1 同批**）、`DECISIONS` **D-04**（边墓碑叫 `<关系名>.del`）、**D-12**（`test_edge_tombstones` 改**三条**）、**D-17**（注入点 = 新钩子 `_pause_after_flip`）、**D-18**（钩子由本 Task 造，spec-2 直接消费）、**D-19**（T-b 三件事同一笔）、**D-20**（数活行必须扫段）

**为什么必须一起落（D-19）**：`.del` 一旦进 `lengths`、而 `_note(del_name)` 没跟上 ⇒ `_recover` 会按 `want=0` 把它**截成 0 字节**；反过来，两者都跟上了但墓碑仍写在提交**之后** ⇒ 下一次 `_begin()` 的 `_drop_orphan_tails()` 会把墓碑截走。**两种中间态都会让"删了会复活"现场复现**，所以这一笔不能拆。

### - [ ] **Step 1a: 先造注入点 `_pause_after_flip`（并自证它真的停在那一步）**

**改 `src/sentidb/multimodel.py`**：

1. `put` / `put_edge` / `put_many` 各加形参 `_pause_after_flip: bool = False`；
2. `_check_write_hooks` 把新形参一起校验（**必须是 bool**；与 `_fail_after` 互斥的规则照旧）；
3. 新增方法：
   ```python
   def _after_flip(self, pause: bool) -> None:
       """提交点**已翻**、`_apply_row_work()`（索引 + 墓碑）**还没跑**——`_pause_after_flip` 停在这里。

       这是 spec-2 §8.1 的 stage 2 `after_flip`（D-18：**只许有一个**，spec-2 直接消费）。
       ⚠️ 它**不在** `put` 的 `try/except` 覆盖范围内（那一段只包到 `_commit_atomically()`）——
       正因如此，"停在这里被杀"才会留下"提交已换、派生结构没改"的真实状态。
       """
       if pause:
           time.sleep(300)
   ```
4. `put` 的调用点必须**在 `except` 之外**：
   ```python
   self._begin()
   try:
       row_id, old_ids, handles = self._write_entity(key, row, values, _fail_after)
       self._before_commit(_pause_before_commit)
       self._commit_atomically()
   except BaseException:
       self._rollback()
       raise
   self._after_flip(_pause_after_flip)     # ← 新增，必须在 except 之外
   self._apply_row_work(key, row_id, old_ids, handles)
   self._after_commit(_pause_after_commit)
   ```

**自证（不能省）**：新增一条用例，**把 `time.sleep` 换成一个会抛的哨兵**，证明钩子真的停在"提交已换、墓碑未写"：

```python
# tests/test_unified_commit.py（追加）
def test_pause_after_flip_stops_between_commit_and_derived_work(tmp_path, monkeypatch):
    """钩子真的停在那一格：调用它时**提交点已翻**，而**墓碑还没写**。

    为什么必须自证：判据建在一个"没被证明存在的钩子"上，等于没建
    （`_fail_now` 的 docstring 为同一件事写过一遍）。
    """
    import sentidb.multimodel as mm

    class _Stop(Exception):
        pass

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v1"},
              vector=[0.1, 0.2, 0.3, 0.4])
    before = store.head

    monkeypatch.setattr(mm.time, "sleep", lambda _s: (_ for _ in ()).throw(_Stop))
    with pytest.raises(_Stop):
        store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v2"},
                  vector=[0.5, 0.6, 0.7, 0.8], _pause_after_flip=True)

    assert store.head == before + 1, "停在钩子时提交点应当**已经**翻过去了"
    # 墓碑还没写：`_apply_row_work` 没跑（下面 Step 1b 的用例把这个后果钉死）
    store.close()
```

**Run:** `python -m pytest -q tests/test_unified_commit.py -k pause_after_flip`
**Expected: FAIL** — `TypeError: put() got an unexpected keyword argument '_pause_after_flip'`

### - [ ] **Step 1b: 写失败测试（三组）**

> **夹具与导入（**照抄，别自己发明**）**
>
> 1. `tests/test_row_segment.py` **没有** `make_segment` 这个夹具（全树 0 命中）。本文件既有的写法是每条用例自己建：
>    ```python
>    def make_segment(tmp_path, name="rel-0001"):
>        """本文件既有写法：路径自己拼、`create=True` 建段（见 `:193-194`）。"""
>        path = tmp_path / f"{name}.rows"
>        return path, RowSegment(path, create=True)
>    ```
> 2. `tests/test_edge_tombstones.py` **有** `make(tmp_path)`，返回 `(path, seg)`，`path = tmp_path/"follow.edges"`（`:28-33`）——直接用它。
> 3. **`import sentidb.multimodel as mm` 在两个文件里都不存在**（`test_unified_commit.py:36-43` 与 `test_delete_many.py:17-28` 的 import 表里没有 `as mm`）。本 Task 在这两个文件里用到 `mm.MultiModelStore` / `mm.PK_COLUMN` / `mm.time` 的用例，**必须自己加**：
>    ```python
>    import sentidb.multimodel as mm
>    ```
>    漏了它，5 条用例会红在 `NameError`——**红在错的地方**。
> 4. `RowSegment(path, *, create=False, fsync=False)`、`GraphSegment(path, *, create=False)`（签名已核）⇒ `RowSegment(path)` / `GraphSegment(path)` 的形状是对的。

```python
# tests/test_row_segment.py（追加）
import struct

_SDB_ROWS = b"SDB\x02"


def test_the_row_tombstone_file_starts_with_a_four_byte_header(tmp_path):
    """spec-1 §3.2 契约表：行墓碑 = **4 字节头 `b"SDB\\x02"`** + 每条 12 字节 `<IQ`。

    没有头的话，3 条旧格式（4 B 一条 = 12 B）按 `<IQ` 解**恰好是一条"合法"记录**
    （前 4 B 当行号、后 4 B 当 seq），既不越界也不报错 —— spec-1 §3.3 的全部理由。
    """
    path, seg = make_segment(tmp_path)          # 用本文件既有夹具
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    assert raw[:4] == _SDB_ROWS
    assert len(raw) == 4 + 12
    row, death_seq = struct.unpack("<IQ", raw[4:])
    assert row == 0
    assert isinstance(death_seq, int) and death_seq >= 0


def test_a_tombstone_file_with_a_foreign_header_is_refused_by_name(tmp_path):
    """spec-1 §3.2：前 4 B ≠ `b"SDB\\x02"` ⇒ `UNSUPPORTED_FORMAT` **+ 重建命令**。"""
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    del_path.write_bytes(b"\x00\x01\x02\x03" + raw[4:])     # 同长度、头不对

    with pytest.raises(ValueError) as caught:
        RowSegment(path)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text
    assert del_path.name in text, "报错必须点名文件"
    assert "重建" in text


def test_a_tombstone_tail_that_is_not_a_whole_record_is_refused_not_truncated(tmp_path):
    """spec-1 §3.2 的"两件不同的事"：**加载**遇到非整条 ⇒ `CORRUPT`（**不**截尾）。

    截尾是 `_recover` 在"回滚"那一侧的职责，不是加载方的。
    v1 的 lenient（截掉尾巴继续）在这一条上必须红。
    """
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    del_path.write_bytes(raw + b"\x07\x08\x09")             # 3 B 残尾

    with pytest.raises(ValueError) as caught:
        RowSegment(path)
    text = str(caught.value)
    assert "CORRUPT" in text
    assert path.name in text and "3" in text, "必须报文件名 + 残尾字节数"


def test_a_tombstone_row_beyond_the_segment_is_refused_not_ignored(tmp_path):
    """越界行号**不许忽略**（v1 的 lenient 是"直接忽略"）。"""
    path, seg = make_segment(tmp_path)
    seg.append(b"row-0")
    seg.tombstone(0)
    seg.close()

    del_path = path.parent / (path.name + ".del")
    raw = del_path.read_bytes()
    del_path.write_bytes(raw + struct.pack("<IQ", 99, 0))   # 这个段里没有第 99 行
    with pytest.raises(ValueError) as caught:
        RowSegment(path)
    assert "CORRUPT" in str(caught.value)
```

```python
# tests/test_edge_tombstones.py（改写 3 条 —— D-12）
# :122  只有一条墓碑 ⇒ 4 字节   →  4 + 4 = 8 字节，且前 4 B 是 b"SDB\x01"
#       ⚠️ **只改 `== 4` 那一行，用例名与两条幂等断言全保留**
#          （原用例是 `test_tombstoning_is_idempotent`：
#           `tombstone_edge(0) is True` / `is False` —— "不许重复写盘"是它真正的覆盖，
#           改个新名字就等于**删掉一条判据**）
# :135  "截尾继续"⇒ 保留       →  "截尾"必须**报错**（另加一条"回滚截断仍保留"的正面用例）
# :150  半条尾巴要被截掉 ⇒ 4  →  改成断言 raises(CORRUPT)，并断言消息含文件名与残尾字节数
_SDB_EDGES = b"SDB\x01"


def test_tombstoning_is_idempotent(tmp_path):            # **原名保留**，只改 :122 那一行
    path, seg = make(tmp_path)
    assert seg.tombstone_edge(0) is True
    assert seg.tombstone_edge(0) is False, "第二次要报'不是新记的'✓"
    seg.close()
    raw = (path.parent / "follow.del").read_bytes()
    assert raw[:4] == _SDB_EDGES, "边墓碑必须有 4 B 头 b'SDB\\x01'"
    assert len(raw) == 4 + 4                      # 边墓碑**只有** edge_id，**没有** death_seq


def test_a_truncated_edge_tombstone_tail_is_an_error(tmp_path):             # 改自 :135/:150
    path, seg = make(tmp_path)
    seg.tombstone_edge(0)
    seg.close()
    del_path = path.parent / "follow.del"
    with open(del_path, "ab") as handle:
        handle.write(b"\x01\x02")                 # 半条
    with pytest.raises(ValueError) as caught:
        GraphSegment(path)
    text = str(caught.value)
    assert "CORRUPT" in text and "2" in text and del_path.name in text
```

```python
# tests/test_unified_commit.py（追加：墓碑进提交点 + 写点前移 + delete_many 的写序）
def test_an_edge_tombstone_is_a_header_plus_four_bytes(tmp_path):
    """**边族与行族共用同一个 8 B 头**（`_DEL v2` 是两族一起改的，不能只验一族）。

    ⚠️ 这个用例名在第二轮审查里被 `:784`/`:901` 两处引用，但**当时并没有写出来** ⇒
    "判据表引用了不存在的用例"。这里把它补上：不补，那两处引用就是死引用。
    红的样子：`assert len(raw) == 8` 失败（今天是 4）。
    """
    from sentidb.storage.graph_segment import GraphSegment

    path = tmp_path / "follow.edges"
    seg = GraphSegment(path, create=True)
    seg.add_edge(0, 1)
    seg.tombstone_edge(0, 2)                 # T-b 之后这个形参存在
    seg.close()

    raw = (path.parent / "follow.del").read_bytes()
    assert len(raw) == 8, f"一条边墓碑 = 4 B 头 + 4 B 记录，实际 {len(raw)}"
    # ⚠️ **两族的头本来就不同**（spec-1 §3.2 契约表）：行是 `b"SDB\x02"`，边是 `b"SDB\x01"`。
    #    我在这条草稿里曾写成 `b"\x02\x00\x00\x00"`——**那是错的**，实现时按 spec 改正了。
    assert raw[:4] == b"SDB\x01", "边族的头是 b'SDB\\x01'（不是行族的 \\x02）"


def test_the_row_tombstone_is_tracked_by_the_commit_point(tmp_path):
    """spec-1 §3.2 ①②：两族 `.del` 进 `lengths`，**值 = 含 4 B 头的总字节数**。

    红的样子：`lengths` 里没有 `.del` 的键（v1），或值少了那 4 字节。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v1"},
              vector=[0.1, 0.2, 0.3, 0.4])
    store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v2"},
              vector=[0.5, 0.6, 0.7, 0.8])
    store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    del_name = "question.rows.del"
    assert del_name in payload["lengths"], f"墓碑必须在提交点里，实际键：{sorted(payload['lengths'])}"
    assert payload["lengths"][del_name] == (tmp_path / del_name).stat().st_size == 4 + 12


def test_a_rollback_does_not_leave_a_row_tombstone_on_disk(tmp_path):
    """spec-1 §3.2 ⑥：`_rollback` 丢弃本笔的内存墓碑、磁盘按提交点截回。

    ⚠️ **失败点必须在"墓碑已经写下去"之后**（`_fail_after="vector"`）。
    v1 那一版用 `_fail_after="row"`：它炸在 `_write_entity:1496`，**一个墓碑字节都没写**
    ⇒ `before == after == 0`、`get_row` 读到 `"v1"` ⇒ **今天就是绿的**，
    既不是 FAIL-first，也杀不了它声称的那个变异。

    ⚠️ **断言必须在 `close()` 之前做**：`_rollback` 不清内存墓碑的后果**只在进程内**
    （`_forget_segments` 抄进 `_row_tombstones` → `_rows_of` 再 `_restore_tombstones()`**只恢复内存**）；
    ⚠️ **T-b 已把这条路径从"`tombstone()` 写回盘"改成"只恢复内存、绝不写盘"**（盘是权威）。
    所以这句话的原文"再 `tombstone()` 写回盘上"**已作废**——那会让重放去改盘上的坐标。
    `close()` 之后 `_row_tombstones` 本来就空了 ⇒ 在重开的新对象上断言，同样是恒绿。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    del_path = tmp_path / "question.rows.del"
    before = del_path.stat().st_size if del_path.exists() else 0

    with pytest.raises(RuntimeError):
        store.put(key, row={"src_id": 9001, "title": "v2"},
                  vector=[0.5, 0.6, 0.7, 0.8], _fail_after="vector")

    # 夹具前提：这一笔**真的**写过墓碑（否则下面的断言什么都没测）
    wrote = del_path.stat().st_size if del_path.exists() else 0
    assert wrote > before, "夹具前提：`_fail_after='vector'` 之前墓碑必须已经写下去"

    # 主判据：回滚之后（**同一进程内**）磁盘回到提交点，且旧行还活着
    after = del_path.stat().st_size if del_path.exists() else 0
    assert after == before, "回滚后墓碑文件必须回到提交点的长度"
    assert store.get_row(key)["title"] == "v1", "内存墓碑不许把旧行留成死的"
    assert store.orphan_tail_bytes() == 0
    store.close()


def test_a_deleted_row_stays_deleted_after_reopen(tmp_path):
    """**删路径的墓碑必须活在提交点里** —— `.del` 进 `lengths` 之后，这一格最容易静默坏。

    今天全树 **没有一条**"删完 `close()` 再 `open()`"的用例（12 处 `delete_many` 调用逐条核过）
    ⇒ 下面这条链**没有任何守护**：
    `delete_many` 把墓碑写在 `_commit_atomically()` **之后**、又从不 `_note`
    ⇒ `_begin()→_drop_orphan_tails()` 与重开时的 `_recover` 取到
    `want = lengths.get(del_name, 0) = 0` ⇒ **整个 `.del` 被截成 0** ⇒ **行复活**。

    判据来源：spec-1 §3.1（"墓碑写在翻指针之后，而 `_begin()` 每次都把超出提交点的字节截掉"）
    + §3.2 ①（"只 glob 不 `_note`，`_recover` 会按 `want=0` 把它截成 0 字节"）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])
    assert store.delete_many([key]) == [1]
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.get_row(key) is None, "删掉的行不许重开后复活"
        # 逐行扫段（D-20：**不许**只信主键索引；这里索引恰好是对的，但判据不该依赖它）
        segment = again._rows_of(key.kind)
        live = [r for r in range(len(segment))
                if (p := again._row_at(key.kind, r)) and str(p.get(mm.PK_COLUMN)) == str(key.src_id)]
        assert live == [], f"扫段还看到活行：{live}"
        assert again.recovered_short == [], "墓碑文件不许比提交点短"
    finally:
        again.close()


def test_delete_many_rolls_back_instead_of_half_deleting(tmp_path):
    """spec-3 §1.3：`delete_many` 补 `_begin` + `try/except → _rollback`。

    红的样子：中途抛异常之后**向量已死、行还活**（反向半删）——今天就是这个形状，
    而且**没有修复路径**（`_pending_dead` 已经提交、行墓碑还没写）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put(EntityKey("question", 9001), row={"src_id": 9001, "title": "v1"},
              vector=[0.1, 0.2, 0.3, 0.4])
    with pytest.raises(RuntimeError):
        store.delete_many([EntityKey("question", 9001)], _fail_after="vector")
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.get_row(EntityKey("question", 9001)) is not None, "行不许被删掉一半"
        assert again.get_vector(EntityKey("question", 9001)) is not None, "向量也不许死"
    finally:
        again.close()
```

```python
# tests/test_delete_many.py（追加：§12-3 复活判据 —— D-17 / D-20）
def scan_live_rows(store, key):
    """**逐行扫段**数同身份活行。

    ⚠️ 不许用 `_row_ids_of`（它走主键索引；那个窗口里索引正指着旧行 ⇒ 恒等于 1，彻底假绿 —— D-20）。
    """
    segment = store._rows_of(key.kind)
    out = []
    for row_id in range(len(segment)):
        payload = store._row_at(key.kind, row_id)
        if payload and str(payload.get(mm.PK_COLUMN)) == str(key.src_id):
            out.append(row_id)
    return out


def test_overwriting_a_key_at_the_flip_leaves_exactly_one_live_row(tmp_path, monkeypatch):
    """**spec-1 §12-3（复活判据）**：`_pause_after_flip` × 覆盖已存在 key ⇒ 重开后活行 == 1。

    今天的行为是 **2**（实测：提交已换、`_apply_row_work` 没跑 ⇒ 旧行没有墓碑）。
    v1 用 `_pause_after_commit` 写这条判据**红不了**：它停在墓碑**之后**，重开恒为 1（D-17）。
    """
    class _Stop(Exception):
        pass

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    key = EntityKey("question", 9001)
    store.put(key, row={"src_id": 9001, "title": "v1"}, vector=[0.1, 0.2, 0.3, 0.4])

    monkeypatch.setattr(mm.time, "sleep", lambda _s: (_ for _ in ()).throw(_Stop))
    with pytest.raises(_Stop):
        store.put(key, row={"src_id": 9001, "title": "v2"}, vector=[0.5, 0.6, 0.7, 0.8],
                  _pause_after_flip=True)
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert len(scan_live_rows(again, key)) == 1, "同身份不许两行活行（这里今天会是 2）"
    finally:
        again.close()
```

**Run:**

```
python -m pytest -q tests/test_row_segment.py tests/test_edge_tombstones.py tests/test_unified_commit.py tests/test_delete_many.py
```

**Expected: FAIL**（逐条）

| 用例 | 现在的具体错法 |
|---|---|
| `…row_tombstone_file_starts_with_a_four_byte_header` | `assert b'\x00\x00\x00\x00'[:4] == b'SDB\x02'` 失败（今天一条墓碑就是裸的 4 B `<I`） |
| `…foreign_header_is_refused_by_name` | `Failed: DID NOT RAISE` |
| `…tail_that_is_not_a_whole_record_is_refused…` | `Failed: DID NOT RAISE`（今天把尾巴截掉继续） |
| `…row_beyond_the_segment_is_refused_not_ignored` | `Failed: DID NOT RAISE`（今天直接忽略） |
| `…an_edge_tombstone_is_a_header_plus_four_bytes` | `assert len(raw) == 8` 失败（今天是 4） |
| `…truncated_edge_tombstone_tail_is_an_error` | `Failed: DID NOT RAISE` |
| `…row_tombstone_is_tracked_by_the_commit_point` | `AssertionError: 墓碑必须在提交点里，实际键：[…无 question.rows.del…]` |
| `…rollback_does_not_leave_a_row_tombstone_on_disk` | `assert 16 == 0`（今天连提交点都还没有这键，`before=0`；写下去之后 `after=16`） |
| `…delete_many_rolls_back…` | `assert get_row(...) is None` → 反了：今天行还活、向量已死 |
| `…overwriting_a_key_at_the_flip_leaves_exactly_one_live_row` | `assert 2 == 1` |

### - [ ] **Step 2: 实现**

**(0) 先立异常的家（否则 A/B 会反向 import 成环）**

`UnsupportedFormat` / `Corrupt` **放在 `src/sentidb/storage/segment_kind.py`**（或同层新建 `storage/errors.py`），`multimodel.py` 从那里 import。
⚠️ **不能放 `multimodel.py`**：`row_segment` / `graph_segment` 在依赖链的**下面**（`multimodel` import 它们）⇒ 反向 import 就是循环。
⇒ 这是对 **T-a** 那句"两者都放模块级、都在 `multimodel.py`"的**修订**：T-a 只用到 `UnsupportedFormat`，把它定义在 `storage` 层、`multimodel` import 进来即可，T-a 的判据不变。两个类都继承 `ValueError`（既有用例断言的就是 `ValueError`）。

**(A) `row_segment.py`**

1. `_DEL = struct.Struct("<IQ")`（12 B：`row_id: u32` + `death_seq: u64`），另加 `_DEL_HEADER = b"SDB\x02"`（4 B）。
2. `_append_tombstone(row, death_seq)`：**判据是"文件大小 == 0"，不是"文件不存在"** —— 0 字节的 `.del` 是**正常中间态**（`_rollback` / `_drop_orphan_tails` / `_recover` 都会把 `want` 截到 0，且该键可以根本不在 `lengths` 里）。写成 `if not is_file()` 会在 0 字节文件上写一条**裸 12 B**（无头）⇒ 下次打开 `(12−4)%12=8≠0` ⇒ `CORRUPT`，**库打不开**。
3. `tombstone(row_id, death_seq=0)`：加可选 `death_seq`（T-b 先由调用方传；T-f 才按 `versions.log` 反查）。**幂等检查保留**（已在集合里 ⇒ 不重复写盘）。
4. **新增只读属性 `del_name`**（= `self._del_path.name`），供 store 侧 `_note()` 用（**不许**让 store 去摸 `_del_path` 私有字段）。
5. `_load_tombstones()` 改成**会报错**的版本：
   - **文件不存在 或 大小为 0 ⇒ 当空文件返回**（0 字节是正常态，不是"头不对"）；
   - 前 4 B ≠ `_DEL_HEADER` ⇒ `UnsupportedFormat`（消息含 `UNSUPPORTED_FORMAT` + 文件名 + "请从 raw 重建"——**不点名具体命令**，见「实施中发现的问题」#3）；
   - `(len - 4) % 12 != 0` ⇒ `Corrupt`（消息含 `CORRUPT` + 文件名 + **残尾 N 字节**，`N` 要单独成词，别只写数字）；
   - 越界行号 ⇒ `Corrupt`（不再忽略）；
   - **`_recover` 的截断语义保留不动**（那是"回滚"那一侧，spec-1 §3.2 的两件事）——**但必须加一道"截断之前"的守卫**：
  ⚠️ **这是实施后才发现的一个真功能洞（T-b 质量审查实测复现，两族都有）**：`.del` 一旦进 `_tracked_names()`，
  **T-b 之前的库**（v1 墓碑是裸 u32、写在提交之后、从不 `_note`）的 `commit.json.lengths` 里**没有 `.del` 键**
  ⇒ `want = lengths.get(name, 0) = 0`，而盘上 `size = 4` ⇒ `os.truncate(path, 0)` ⇒ **墓碑文件在
  `RowSegment`/`GraphSegment._load_tombstones` 看到它之前就被截成 0**；0 字节又被当成"正常中间态"
  ⇒ 两条新加的 `UNSUPPORTED_FORMAT` 分支在**唯一真实入口（store 开库）上永远进不去**。
  **后果：被删的行/边复活**（实测 `question.rows.del` 4→0 后扫段看到行又活了；`follow.del` 4→0 后
  `edge_count==1`、`out_neighbors` 把那条边吐回来），而 `recovered_tails` 把"**已提交的旧墓碑**"误报成
  "崩在提交前的孤儿"——**连报错都指错方向**。
  **正确做法**：截断**之前**对 `name.endswith(TOMBSTONE_SUFFIX)` 先读前 4 字节验族指纹
  （行 `b"SDB\x02"` / 边 `b"SDB\x01"`）：`size >= 4` 且不等于本族头 ⇒ 抛 `UnsupportedFormat` + 重建提示，
  **一个字节都不动**；只有头正确（v2 的未提交尾巴）才按 `want` 截。
  **必备用例（两族各一，store 级、不是直接构造段）**：旧格式 `.del` + `lengths` 里没有 `.del` 键
  ⇒ 开库抛 `UnsupportedFormat`，且**文件字节原样**（不许"先截后报"）。
  ⚠️ 现有用例之所以全绿而洞还在：`test_row_segment.py` / `test_edge_tombstones.py` 是**直接构造段**，
  绕过了 `_recover`。**凡是"旧文件识别"的判据，都必须有一条走 store 开库路径的用例。**

**(B) `graph_segment.py`**：与 (A) 同形，但 `_DEL = struct.Struct("<I")` **不变**、`_DEL_HEADER = b"SDB\x01"`、**记录里没有 `death_seq`**（spec-1 §4.2：边没有版本）。`del_name` 属性同加。**0 字节文件同样当空**。

⚠️ **两处不能照抄行段**：
- `_load_edge_tombstones()` 在 `_scan()` **之前**跑（`graph_segment.py:152`），所以"越界边号"此刻**还不知道**段里有多少条边 ⇒ 越界校验要挪到 `_scan()` **之后**（或挪进 `_scan()` 里），否则 `len(self._offsets)` 还不存在。
- `GraphSegment(create=True)` **不清** `.del`（`graph_segment.py:131-137`），而 `RowSegment(create=True)` 清（`row_segment.py:135`）。⇒ 段被重建后旧 `.del` 里的边号**必然越界**，改成报错会连带打红"重建段"那一族。**本 Task 只对行段做越界报错**；边段的越界校验**归 T-g**（那里才有 `AS OF` 的边语义与端点一致性），并在本节记一句理由。
  ⚠️ **更正**：先前这里写的是"留到 T-f"，而 T-f 全文**没有一项**关于边墓碑 ⇒ 那条"留到"是**丢活的**。现在改成**归 T-g**；T-f 的动作里**不含**边段越界。

**(C) `multimodel.py`**

1. `_tracked_names()` 加两族墓碑（`TOMBSTONE_SUFFIX` 从 `sentidb.storage.segment_kind` import —— 它现在只 import 了 `suffix_of` 一类）：
   - 行：**以 `<kind>.rows` 存在为前提**，存在才把 `<kind>.rows.del` 加进去（**不是**无脑 glob `*.rows.del`）。
     ⚠️ **这一格实施时改了写法，属一级裁定**：原计划写的是 `glob(f"*{ROW_SUFFIX}{TOMBSTONE_SUFFIX}")`（`*.rows.del`），
     实现用的是"主文件在才认"。**以实现为准**，理由：主文件不在、只剩一个 `.del` 的目录**不该被认成"有墓碑"**
     （`_recover` / `_load_commit` 的 traces / 段对象都不会打开它），否则一个游离的 `.del` 就能让库在开库期报 `UnsupportedFormat`
     或被截断。**代价（已登记）**：那种"只剩行 `.del`"的旧文件**不进** `_recover`、不进 `traces`，`create()`/`_rows_of(create=True)`
     会把它 `unlink` 掉——**这是有意的**（主文件没有 ⇒ 那些墓碑没有指代对象）。
   - 边：**不要**用 `*.del`（会与行墓碑撞），而是**枚举 `*{EDGE_SUFFIX}`，剥掉 `.edges` 再拼 `.del`**，存在才加（D-04：真名是 `follow.del`）。
   - ⚠️ **副作用要预判**：`orphan_tail_bytes()` 也走 `_tracked_names()` ⇒ 从此这两族文件会被算进"孤儿尾字节"。全树约 20 处 `orphan_tail_bytes() == 0` 的断言会跟着变敏感；**Step 4 若发现它们红，先确认是"真的多算了"还是"`.del` 有未提交尾巴"**。
2. **墓碑写点前移 —— 一共三处，不是一处**（spec-1 §3.2 ③ 说的是"**墓碑写入**挪到提交之前"，不是"覆盖时的墓碑"）：

   | # | 位置 | 挪到哪 |
   |---|---|---|
   | ① | `_apply_row_work:1511`（`put` 覆盖旧行） | `_write_entity` 里：追加新行**之后**、`_fail_now("row")`/`_append_vector` **之前** |
   | ② | `_write_row_only`（`put_row` / `put_many` 的 `RowOp` 走这条） | 同上形状——**漏了它，`put_row` 从此不打墓碑**，"同一身份写第二遍是换掉"直接死 |
   | ③ | `delete_many:1653`（行墓碑）+ `:1657`（边墓碑，`tombstone_edge` 的**唯一**调用点） | `_commit_atomically()` **之前**；每次追加后 `self._note(segment.del_name)` |

   ⚠️ **③ 才是最容易漏的那一处**：`.del` 一进 `_tracked_names()`，删路径写在提交之后、又从不 `_note` 的墓碑会让 `_begin()→_drop_orphan_tails()` 与重开时的 `_recover` 取到 `want = lengths.get(del_name, 0) = 0`，把整个 `.del` **截成 0** —— 就是 D-19 写的那条机理，被原样搬到删路径上。**今天全树没有一条"删完 close 再 open"的用例**（12 处 `delete_many` 调用逐条核过）⇒ 这个洞会**静默上线**，所以 Step 1b 必须补那条用例。
3. `_write_edge` **没有墓碑**（它只 `add_edge` + `_note(segment.path.name)`）⇒ **不要**在这里加任何"删旧边"的逻辑，那是行为变更，不是搬写点。边墓碑只来自 ③。
4. `_rollback()`：**在 `_forget_segments()` 之后**清空 `self._row_tombstones`。
   ⚠️ 顺序是硬要求：`_rollback` 最后一行是 `_forget_segments()`，而它会把**当前段对象内存里的**墓碑抄进 `_row_tombstones`（`multimodel.py:2033-2035`）。先清后抄 = 白清，§3.2 ⑥ 一点没落实。
5. `delete_many(self, operations, *, _fail_after=None)`：**加这个形参**（今天没有），`_check_write_hooks(_fail_after, ("vector", …), False, False)`，并在"把活向量行号记进 `_pending_dead` 之后、提交之前"调 `_fail_now("vector", _fail_after)`。开头 `self._begin()`；把"提交之前的全部写（含 ③ 的两族墓碑）"包进 `try/except BaseException: self._rollback(); raise`；**索引更新留在 `try` 外**（与 `put` 同一形状）。
6. `_recover()`：**新增一格** —— 某名字在 `lengths` 里、但盘上文件**不存在** ⇒ 记进 `recovered_short`（今天 `if not path.is_file(): continue` 会静默跳过）。`.del` 进了提交点之后，这一格的含义就是"**提交过的墓碑整份消失**" ⇒ 行静默复活，而唯一能发现它的是重开之后的 `verify()`，且没有任何读数指向它。
7. `_check_write_hooks` 加第 5 个形参时**必须带默认值**：`put_edge`（`:1525`）与 `_check_batch_shape`（`:1763`）都以 **4 个位置参数**调它。

**(D) `put_edge` / `put_many` 的钩子落点**

- `put_edge`：与 `put` 同形 —— `except` 之后、`_after_commit` 之前插 `self._after_flip(_pause_after_flip)`。
- `put_many`：形参要穿到 `_check_batch_shape`；`_after_flip` 插在**唯一那次** `_commit_atomically()` 之后、`_apply_row_work` 循环之前。
  这两个落点**必须给出代码**（不能只写"同理"）——`put_many` 的公共 `try` 与 `_apply_row_work` 的顺序见 `multimodel.py:1707-1737`。

### - [ ] **Step 3: 同步两个变异脚本的锚点（**必须同一笔**）**

`test_mutation_anchors.py` 会对每个 `mutation_*.py` 跑 `--check`；源码文本一改锚点就过期 ⇒ **同一笔里必须同步**：

| 脚本:行 | 锚的是什么 | 怎么改 |
|---|---|---|
| `mutation_line5_task5_multimodel.py` **M07（`:184-187`）** | 「docstring 尾 + `for old in old_ids:` 三行」（`_unindex_row` 与 `tombstone` 在**同一个连续块**里） | 墓碑搬走后同一个连续锚点**再也表达不出 M07 的语义**（"保留墓碑、只拆掉下索引"）⇒ M07 改成锚**只剩 `self._unindex_row(key, old)` 一行**，变异成 `pass`；**另加 M08'**：锚新位置（`_write_entity` 里的 `tombstone` + `_note` 两行），变异成删掉这两行 |
| `mutation_line5_task5_multimodel.py` **M08（`:189-192`）** | 同一块的另一种变异 | 同上，跟着新位置走 |
| `mutation_line5_task9_unified_commit.py` **M44（`:489-492`）** | `_write_entity` 里「`append` → `_note` → `_pending_row_ids` → `_fail_now("row")`」**5 行连续文本** | **这才是真正会过期的那条**：往中间插墓碑就断。按插入后的新文本重写锚点 |
| ~~`mutation_line5_task5_multimodel.py:120`~~ | — | **不用动**：那是 `_UPDATE_BLOCK` 常量的第三行，`MUTANTS` 里 **0 引用** ⇒ `--check` 看不到它（`--check` 只遍历 `MUTANTS + REVERSE`）。顺手可删这个死常量 |
| ~~`mutation_line5_task9_unified_commit.py:152`~~ | — | **不用动**：那是常量 `A_PUT_INDEX_MOVE` 里的行，**0 引用**，同样不参与 `--check` |

**Run:** `python scripts/mutation_line5_task5_multimodel.py --check` / `... task9 ... --check`
**Expected:** 两个都退 0（退出码非 0 ⇒ 锚点没对齐，回去改）。

### - [ ] **Step 4: 改三条既有断言（D-12，**实测必红**）**

| 文件:行 | 今天断言 | 为什么必红 | 改成 |
|---|---|---|---|
| `tests/test_edge_tombstones.py:122` | 一条墓碑 `.stat().st_size == 4` | 加了 4 B 头 ⇒ 8 | `== 4 + 4`，并断言前 4 B == `b"SDB\x01"` |
| `tests/test_edge_tombstones.py:135`（def 在 135，docstring 在 136） | "截尾继续"（`test_a_truncated_tombstone_tail_is_tolerated`） | spec-1 §3.3 要求**报错** | 改名 `…_is_an_error`，断言 `raises(CORRUPT)` + 消息含文件名与残尾字节数 |
| `tests/test_edge_tombstones.py:150` | 截尾后 `.stat().st_size == 4` | 同上 | 随上一条一起改（不再截尾，所以没有"截完还是 4"这回事） |

**Run:**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）（T-a 之后是 2171；本 Task **净增 10**：钩子自证 1 + 行墓碑 4 + 进提交点 1 + 回滚 1 + `delete_many` 回滚 1 + **删后重开 1** + 复活判据 1 = **10**。边墓碑那两条是 `:122` 与 `:135/:150` 的**改写**——**保留原用例名、只改断言**（`test_tombstoning_is_idempotent` 的两条幂等断言不许丢），所以不增减总数）。

> ⚠️ 我先前写错过两次这个数（`2181` / `2182`）。**以本节为准**：改写的三条**净 0**，新增**净 10**。

> 若数字不符：先分辨"新格式让某个夹具失效"还是"真改坏了"。**不许**放宽断言。

### - [ ] **Step 5: 提交（**只有一笔**）**

```bash
git add src/sentidb/storage/row_segment.py src/sentidb/storage/graph_segment.py src/sentidb/multimodel.py \
        src/sentidb/storage/segment_kind.py \
        tests/test_row_segment.py tests/test_edge_tombstones.py tests/test_delete_many.py tests/test_unified_commit.py \
        scripts/mutation_line5_task5_multimodel.py scripts/mutation_line5_task9_unified_commit.py
git commit -m "feat(temporality): _DEL v2（两族 4B 头 + 行 12B/边 4B）+ 墓碑进提交点与其写点前移 + delete_many 补回滚 + _pause_after_flip"
```

**提交前四查**：① 全量全绿（基线 + 实测净增）；② `check_doc_references` 悬空 0；③ `git status` 只剩本 Task 的 9 个文件（计划文件不算）；④ 两个变异脚本 `--check` 都退 0。

### - [ ] **Step 6: 变异测量（提交后）**

一次性脚本（`_scratch/`，不入库）：

| 变异 | 该被哪条用例杀 |
|---|---|
| 行墓碑不写 4 B 头 | `…row_tombstone_file_starts_with_a_four_byte_header` |
| 两族用**同一个**头字节 | `…an_edge_tombstone_is_a_header_plus_four_bytes` |
| `(len-4) % 12` 检查退回"截尾继续" | `…tail_that_is_not_a_whole_record…` |
| 越界行号退回"忽略" | `…row_beyond_the_segment…` |
| `.del` 只 glob 不加 `_note` | `…row_tombstone_is_tracked_by_the_commit_point`（`lengths` 缺键） |
| 墓碑不挪前（仍在 `_apply_row_work`） | `…overwriting_a_key_at_the_flip…`（活行 == 2） |
| `_rollback` 不清内存墓碑 | `…rollback_does_not_leave_a_row_tombstone_on_disk` |
| `delete_many` 不补 `_begin`/`try` | `…delete_many_rolls_back…` |

**必须重跑的既有变异体**（锚点改了就必须重跑，否则读数不可信）：

```
python scripts/mutation_line5_task5_multimodel.py
python scripts/mutation_line5_task9_unified_commit.py
```

**Expected:** 与改动前的读数**逐条对得上**（或每条差异都有说明）。

---

## Task T-c: `versions.log`（17 B `<BQII` + `KIND_CODE`）与 `versions-by-key.tsv`

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_versions_log.py`（新）、**`tests/test_batch_commit.py`（改：批 vs 逐条的逐字节口径）**、**`scripts/mutation_line5_task9_unified_commit.py`（重锚 M44）**、**`tests/test_unified_commit.py`（改：两条 kill 用例的期望集必须补上版本账两文件）**

**spec 裁定承接：** spec-1 §6.2 第 2 条（`versions.log` 的**字节契约**：17 B `<BQII`、无头、进 `lengths`、写入点在提交之前、**不可重建 ⇒ 事实来源**）、同条末尾（`committed_rows[kind] == Σ n_rows` 的**对拍**——**对拍本身在 T-e**）、§6.2 第 3 条（`versions-by-key.tsv` 的**文本行契约**、按前两列排序、`_recover` 截到最后一个 `\n`、末行无 `\n` ⇒ **截掉该行不报错**、可从 `versions.log` + 行段重建）、§6.2 的 **`KIND_CODE` 表**（6 项，`follow` 不写）+「**加载时全覆盖校验**」、`DECISIONS` **D-05**（显式常量表，**不许** `list(_Kind).index()`）、**D-02**（对拍口径 = `Σ n_rows`，不是与尾行对拍）

**依赖**：T-a（`next_seq` / `head` 与只读口）+ **T-b**（`Corrupt` 类住在 `storage/segment_kind.py`，本 Task 要 `import` 它）。⚠️ 漏 T-b 会让执行者以为"`Corrupt` 是 T-c 自己造"。

**为什么它是"事实来源"而不是派生索引**：行段**没有 `seq` 列**、`commit.json` 只存 HEAD ⇒ 一旦这 17 字节的记录丢了，**任何东西都推不回"哪一版在哪个 `seq`"**。所以它必须进提交点、必须在提交之前写、必须和 `committed_rows` 对拍——这三件缺一条，`HISTORY` 就退化成猜。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_versions_log.py
"""`versions.log`（事实来源）与 `versions-by-key.tsv`（可从前者重建）的契约。

判据来源：spec-1 §6.2 第 2 / 第 3 条 + `KIND_CODE` 表；`DECISIONS` D-05 / D-02。
"""
import json
import struct

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm

REC = struct.Struct("<BQII")        # kind:u8 + seq:u64 + start_row:u32 + n_rows:u32 = 17 B
ROWS_DEL = 17


def versions_bytes(root):
    path = root / "versions.log"
    return path.read_bytes() if path.exists() else b""


def make_question(store, src_id, title="t"):
    store.put(EntityKey("question", src_id), row={"src_id": src_id, "title": title},
              vector=[0.1, 0.2, 0.3, 0.4])


def test_kind_code_is_an_explicit_table_of_exactly_six_kinds():
    """`DECISIONS` D-05：显式常量表，**6 项**（`_Kind` 有 7 个成员，`follow` 不写）。

    红的样子：用 `list(_Kind).index()` 生成 ⇒ 表里会出现 7 项（或 0 起算，与 `seq=0` 撞）；
    或把 `follow` 写进去 ⇒ 下游 `Σ n_rows` 的求和域多一个恒 0 的 kind。
    """
    assert set(mm.KIND_CODE) == {"user", "question", "answer", "article", "pin", "comment"}
    assert "follow" not in mm.KIND_CODE
    assert sorted(mm.KIND_CODE.values()) == [1, 2, 3, 4, 5, 6]
    # 显式表，不是"声明序的副产品"：这一条挡住 list(_Kind).index() 的实现
    assert mm.KIND_CODE["user"] == 1 and mm.KIND_CODE["comment"] == 6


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


def test_two_commits_append_two_records_and_lengths_tracks_the_file(tmp_path):
    """进 `lengths`（值 = 总字节数）；两次提交 ⇒ 两条记录、`seq` 严格递增。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    make_question(store, 9002)
    store.close()

    raw = versions_bytes(tmp_path)
    assert len(raw) == 2 * ROWS_DEL
    recs = [REC.unpack_from(raw, i) for i in range(0, len(raw), ROWS_DEL)]
    assert [r[1] for r in recs] == sorted(r[1] for r in recs), "seq 必须递增"
    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert payload["lengths"]["versions.log"] == len(raw)


def test_an_unknown_kind_code_is_refused_at_load(tmp_path):
    """加载时**全覆盖校验**：`set(KIND_CODE) == 6 个有行段的 kind`，码不在表里 ⇒ `CORRUPT`。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / "versions.log"
    raw = bytearray(versions_bytes(tmp_path))
    raw[0] = 99                                     # 表里没有这个码
    path.write_bytes(bytes(raw))
    retarget(tmp_path, "versions.log", len(raw))

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "CORRUPT" in str(caught.value)


def test_a_torn_record_is_refused_at_load(tmp_path):
    """`n % 17 != 0` ⇒ `CORRUPT`（**加载**这一侧必须报错）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / "versions.log"
    raw = versions_bytes(tmp_path)
    path.write_bytes(raw + b"\x01\x02")             # 2 B 残尾
    retarget(tmp_path, "versions.log", len(raw) + 2)

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    assert "CORRUPT" in str(caught.value)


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
        mm.PutOp(EntityKey("comment", 5), row={"src_id": 5, "title": "c5"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9), row={"src_id": 9, "title": "q9"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    lines = (tmp_path / "versions-by-key.tsv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3, f"一次批提交应写 3 个区间，实际 {lines}"
    # 按**前两列**（kind, _sort_key(src_id)）有序 —— 用字符串比较就是这条判据本身
    pairs = [tuple(line.split("\t")[:2]) for line in lines]
    assert pairs == sorted(pairs), f"本次 run 必须按 (kind, _sort_key) 有序：{pairs}"
    assert [p[0] for p in pairs] == ["comment", "question", "question"]
    # 同一 kind 内：9 排在 100 之前（保序编码，不是字典序）
    q = [p[1] for p in pairs if p[0] == "question"]
    assert q == [mm._sort_key(9), mm._sort_key(100)], f"同一 kind 内必须按 _sort_key 升序：{q}"


def test_a_last_line_without_a_newline_is_dropped_not_an_error(tmp_path):
    """spec-1 §6.2 第 3 条：末行无 `\\n` ⇒ **截掉该行**（崩在半行的残尾）。

    ⚠️ 与墓碑的"必须报错"**刻意不同**：这里丢的是一行**派生索引**，可由 `versions.log` 重建。
    红的样子：报 `CORRUPT`（把两件不同的事混成一件）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    make_question(store, 9001)
    store.close()

    path = tmp_path / "versions-by-key.tsv"
    raw = path.read_bytes()
    path.write_bytes(raw + b"question\t0000009\t0\t1")   # 半行、无换行
    retarget(tmp_path, "versions-by-key.tsv", len(raw) + len(b"question\t0000009\t0\t1"))

    opened = mm.MultiModelStore(tmp_path, embedding=None)     # 不许抛
    try:
        assert opened.version_index_size() == 1, "半行必须被丢掉，其余照旧"
    finally:
        opened.close()


def test_the_key_index_can_be_rebuilt_from_the_log_and_the_row_segments(tmp_path):
    """spec-1 §6.2 第 3 条「**重建**」：同一条 `versions.log` + 行段 ⇒ TSV 两次重建**字节相同**。

    这是它敢用文本行的唯一理由（spec 原话）。红的样子：重建时依赖了 TSV 自己。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    for src in (9001, 9002, 9003):
        make_question(store, src)
    store.close()

    first = (tmp_path / "versions-by-key.tsv").read_bytes()
    # **先把现成的 TSV 删掉**：不删的话，"直接抄一遍现成文件"的实现也能过
    #   ⇒ 那是一条永远抓不到"来源错"的弱判据（charter §9 原则 2）。
    (tmp_path / "versions-by-key.tsv").unlink()
    rebuilt = mm.MultiModelStore.rebuild_version_index(tmp_path)   # 只读 versions.log + 行段
    assert rebuilt == first


def retarget(root, name, size):
    """把提交点里某个名字的长度改成 `size`（照 `tests/test_unified_commit.py` 的 `_retarget`）。

    不做这一步，`_recover` 会按旧长度把新写的字节截掉 ⇒ 用例红在"文件短了"而不是判据。
    """
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
```

**Run:**

```
python -m pytest -q tests/test_versions_log.py
```

**Expected: FAIL**（8 条）

| 用例 | 现在的具体错法 |
|---|---|
| `test_kind_code_is_an_explicit_table…` | `AttributeError: module 'sentidb.multimodel' has no attribute 'KIND_CODE'` |
| `test_one_commit_writes_exactly_one_seventeen_byte_record` | `assert 0 == 17`（`versions.log` 不存在） |
| `test_two_commits_append_two_records…` | 同上（`0 == 34`），且 `payload["lengths"]` 里没有这个键 |
| `test_an_unknown_kind_code_is_refused_at_load` | 先红在第 2 条（文件不存在 ⇒ `write_bytes` 前 `versions_bytes` 是空字节，`raw[0] = 99` → `IndexError`）⇒ **本 Task 实现后才有意义**；实现前记为"红在 `IndexError`"，实现后应红在 `DID NOT RAISE` |
| `test_a_torn_record_is_refused_at_load` | `DID NOT RAISE` |
| `test_versions_by_key_is_written_sorted_within_the_run` | `FileNotFoundError: versions-by-key.tsv` |
| `test_a_last_line_without_a_newline_is_dropped_not_an_error` | `FileNotFoundError` |
| `test_the_key_index_can_be_rebuilt…` | `AttributeError: … no attribute 'rebuild_version_index'` |

> ⚠️ 第 4 条的"实现前"红法不干净（`IndexError` 而非判据）。**处理办法**：实现时先让它能跑（`versions.log` 有了），再确认它红在 `DID NOT RAISE`；两次读数都记进报告。**不许**把它当成"已经红过了"。

### - [ ] **Step 2: 实现**

**(A) `KIND_CODE`**（模块级常量，`DECISIONS` D-05）：

```python
#: `versions.log` 的 `kind` 字节。**显式表**（D-05）：`versions.log` 是不可重建的事实来源，
#: 没有第二份账可对拍 ⇒ 不许让它跟着 `_Kind` 的声明序漂。
#: ⚠️ 老实说：`comment=6` 与"跳过 follow 再 enumerate"的结果**同值** ⇒ 下面那条"这是显式表"
#:    的断言**抓不到**那种实现（实测已核）。它只能挡住"不跳 follow"的最粗写法。
KIND_CODE = {"user": 1, "question": 2, "answer": 3, "article": 4, "pin": 5, "comment": 6}
KIND_NAME = {code: name for name, code in KIND_CODE.items()}
```

**导入**：`Corrupt` 是 **T-b 在 `src/sentidb/storage/segment_kind.py` 建的**（见 T-b 的 (0) 节）⇒ 本 Task 写 `from sentidb.storage.segment_kind import Corrupt`，**不许**再造一个同义类。

**(B) `versions.log`**

1. 常量：`VERSIONS_LOG = "versions.log"`、`_VERSION_REC = struct.Struct("<BQII")`（实测 `calcsize == 17`）。
2. **登记点**（内存里，不落盘）：`_write_entity` / `_write_row_only` 追加行之后，往 `self._pending_versions` 登记一条 `(kind, start_row, n_rows, seq)`：
   - **合并规则**：**只在"本笔的登记表里"合并**，且**同 kind、同 key、同 seq、新行号正好接上一条的末尾**四条同时成立才合并；**跨 `seq` 绝不合并**、跨 `_begin()` 绝不合并。
     ⚠️ **"同 key"这一条是第二轮审查加的，不能省**：`versions-by-key.tsv` 是**一行一个区间、只带一个 `src_id`**（本节第 (C) 条）。若允许跨 key 合并（`question 9001` 与 `question 9002` 在同一笔里相邻 ⇒ 合成一条 2 宽区间），那条 TSV 行只能写其中一个 `src_id` ⇒ **另一个 key 凭空少一版**，被写进去的那个**白白多一版宽区间**（`read_raw(start_row)` 只读第一行，摘要也不对），而且**没有任何判据抓得到**（T-i 的 4 条用例都是"一次 put 一个实体"）。真实装载器按 kind 批写，几乎每条都是这种形状。
     ⚠️ **"上一条"必须钉成"本笔登记表里该 kind 的**紧邻的那一条**"，不是"文件里最后一条记录"**：行号永远连续（每次 `put` 追加一行），若按"文件里最后一条"找，就会**跨提交合并**。`test_two_commits_append_two_records…`（`len == 34`）能杀它，但规则本身必须写死。
     ⚠️ 这条还决定 **T-f** 的 `test_two_ranges_of_the_same_kind…` 的造法：**必须用同一个 key 造两个不相邻的区间**（同一 key 写两次 ⇒ 行号相邻会被合并成一条；要造两条，得让中间的提交插入**别的 kind** 的行，或直接手写 `versions.log`），**不许**再用"两个不同 key"那种夹具（那正是被本条禁掉的形状）。
   - 批提交里 kind 交错时会出现"同一个 `seq` 下同 kind 两条记录"，那是**合法的**（记录的是区间，不是 kind 的唯一性）。spec §6.2 的量级格写"此后每次提交 1 行"是**单实体提交**的读法；真装载器按 kind 分组 ⇒ 一次提交 ≥6 条。**以区间语义为准**。
3. **落盘点（钉死）**：`_before_commit()` 里、**`self._fsync_pending()` 之前**。
   ⚠️ **三个坑，必须一起处理**（这是本 Task 最容易打红既有用例的一处）：
   - `_before_commit` 的前两行是变异体 **M45 的锚点原文**（`mutation_line5_task9_unified_commit.py` 的 `A_FSYNC`）⇒ 插在 `_fsync_pending()` **之后**会破锚点；插在**之前**则不动那两行（**本 Task 选之前**）。
   - 落盘后 `self._note(VERSIONS_LOG)`（`_note` 记 `stat().st_size`，写完才有字节）。
   - **本笔无登记记录 ⇒ 一个字节都不写、也不创建文件**（`put_edge` / 纯删的批 / `_before_commit` 的另外三个调用点都会走到这里）。无条件写 `b""` 会造出 0 字节文件并 `_note` 进 `lengths`，改变"边库的文件集合"。
4. **加载点**：`__init__` 里 **`_recover()` 之后**新增 `self._load_versions()`。
   ⚠️ **原计划把"必须在 `_recover` 之后"当成承重条件，实测不成立，已订正（T-c 的 N1）**：
   - **单独**把 `_load_versions()` 挪到 `_recover()` 之前是**等价变异**（实测不红）——因为读侧本来就**按 `lengths` 切片**，未提交尾巴在切片之外；默认值改成 `.get(..., 0)` 之后连"键不存在"那一格也读 0。
   - **真正会红的是"早加载 + 读整份文件"这个组合**（读整份时才把尾巴当提交）。
   ⇒ 承重的是「**按提交点那一段读**」，**不是**"加载点必须在后"。
   **同一句 `_load()` 的警告仍然有效**（挂 `_load` 就是截断前解析）：它的意思是"**不要读整份**"，改成"承重的是按 `lengths` 切片"来讲。
   加载规则（不变）：文件不存在 或 大小为 0 ⇒ 空；`n % 17 != 0` ⇒ `Corrupt`（消息含 `CORRUPT` + **文件名** + **残尾 N 字节**）；`code not in KIND_NAME` ⇒ `Corrupt`。
5. `_tracked_names()` 加 `VERSIONS_LOG`（`_recover` 截到 `lengths`）。"提交点有键、盘上文件不存在"这一格 **T-b 已在 `_recover` 里全局补了 `recovered_short`**，本 Task 不重复做，只在承接里引一句。
6. 只读口 **`version_records() -> tuple[NamedTuple(kind, seq, start_row, n_rows), ...]`**（按文件顺序）。**返回类型写死**——T-f 要拿它做区间反查。
7. **"加载时全覆盖校验"降级为构造期断言**：`set(KIND_CODE) == {k.value for k in HAS_ROW}`，不等在**模块导入时**就炸。
   ⚠️ 它**不可判**（要判它得能改 `_Kind`）⇒ 不写成 pytest 用例，也不许在用例 docstring 里声称测了它。

**(C) `versions-by-key.tsv`**

1. 常量：`VERSIONS_BY_KEY = "versions-by-key.tsv"`。
2. **写入点**：与 `versions.log` **同一批**（`_before_commit()` 里，紧跟其后）。**一行对应一个区间**（不是一行对应一行数据）：
   `<kind>\t<_sort_key(src_id)>\t<start_row>\t<n_rows>\t<seq>\n`
3. **`src_id` 从哪来（钉死，别用 `_row_at`）**：直接取**写行时手里已有的** `key.src_id`（`_write_entity` / `_write_row_only` 都有 `key`），随登记一起存进 `_pending_versions`。
   ⚠️ **绝对不能**用它 `self._row_at(kind, start_row)` 去读：T-b 之后墓碑写在**提交之前**，而"同一个身份在同一笔里写两次"会让**区间首行已经打了墓碑** ⇒ `_row_at` 返回 `{}` ⇒ 取不到 key（`tests/test_batch_commit.py` 里就有这个形状，且它自己断言 `rows_in("answer") == 2`，即该 kind 段为空）。
   后果不是报错，而是**静默丢一格索引**：`HISTORY OF` 少一版，而重建侧按同一错误逻辑算 ⇒ `rebuilt == first` 仍绿，**抓不到**。
4. **有序 run**：本笔的若干行**先按 `(kind, _sort_key(src_id))` 排序**再写。**不保证全文件有序**（H19：追加式有序 run）。
5. `_tracked_names()` 加 `VERSIONS_BY_KEY`。
6. **`_recover` 的截断（这一格不能漏）**：对 `.tsv` 截到**最后一个 `\n`**（截掉的字节数记进 `recovered_tails`）。
   ⚠️ 漏了它的后果不是"多一行"，而是**下一次提交把新行接在半行后面** ⇒ 半行 + 新行合成一行 ⇒ 要么 5 段校验报 `CORRUPT`（把正确实现判成损坏），要么解出一个**错误的区间**。
7. **加载**：文件不存在 或 大小为 0 ⇒ 空；**末行无 `\n` ⇒ 丢掉该行**（第二道保险，不报错——与墓碑刻意不同）；其余行按 `\t` 切 **5 段**，段数不对 ⇒ `Corrupt`。建 `(kind, key) → [区间]` 的 dict。
   只读口 **`version_index_size() -> int`**：返回**索引里 `(kind, key)` 的条目数**（不是字节数、不是区间数）——名字容易被读成字节数，docstring 必须写死这一句。
8. **`rebuild_version_index(root)`**（`@staticmethod`）：只用 `versions.log` + 行段，重算整份 TSV 并返回 `bytes`。
   - **不许读现存的 TSV**；
   - **口径钉死**：按 `seq` **回放 run**（run 内按 `(kind, _sort_key(src_id))` 排序，run 间按写入序），**不做全局排序**——否则在"提交序与 key 序不一致"的库上，重建与增量写出会给出不同字节；
   - 取 `src_id` 时**不能**走 `_row_at`（墓碑行返回 `{}`）⇒ 本 Task 先用一个**不看墓碑的原始读**（`RowSegment.read` 的底层偏移读，或直接 `self._rows_of(kind)` 的偏移表 + `read_raw` 的前身）；spec-1 §5 的 `read_raw` 由 **T-g** 正式提供，**这里只允许写一个私有的 `_read_row_ignoring_tombstones(kind, row_id)`，并在 T-g 落地时换成 `read_raw`**。

**(D) 锚点与既有用例的同步（**同一笔，缺一即全量红**）**

| 对象 | 为什么会被本 Task 打红 | 怎么改 |
|---|---|---|
| `tests/test_batch_commit.py:665` `test_the_batch_reads_and_writes_are_the_same_as_one_by_one` | 它对**每个非 commit 文件逐字节比**、对 `lengths` **整字典比**。而 `versions.log` / `versions-by-key.tsv` **天然随提交粒度变**：`ops` 里 kind 交错 ⇒ 批提交 3 条 51 B、逐条提交 5 条 85 B | **口径改成**：这两个文件不比字节，改比"**每 kind 的 `Σ n_rows` 相等 + 每 kind 的区间并集相等 + 每 `(kind, src_id)` 的版本数相等**"；**其余文件仍逐字节不变**。⚠️ 同时回去改 **T-a** 那张表里"`lengths` 的比较保留"那句（它对这两个键不成立） |
| `tests/test_unified_commit.py:631` 与 `:678`（两条 kill 用例） | 它们断言 `dict(again.recovered_tails) == torn`，而 `torn` 只含**硬编码的 3 个名字** ⇒ 多出 `("versions.log", 17)` 就红 | 把 `torn` 的口径从"硬编码 3 个名字"改成"**目录里超出提交点的字节**"（从 `lengths` 与 `stat` 现算），或把新键显式加进期望集 |
| `mutation_line5_task9_unified_commit.py` **M45**（`A_FSYNC`，锚 `_before_commit` 的前两行） | 落盘点选在 `_fsync_pending()` **之前** ⇒ 那两行**没动** ⇒ **锚点安全**（这是选"之前"的三个理由之一） | **不用改**；但若执行时改了 `_fsync_pending()` 的名字或顺序 ⇒ 必须重锚并重跑 |
| `mutation_line5_task9_unified_commit.py` **M44**（锚 `_write_entity` 里 `append → _note → _pending_row_ids → _fail_now` 五行） | 本 Task 要求"追加行之后登记一条"⇒ 正落在这五行**中间** | **按插入后的新文本重写 M44 的锚点**，并重跑 |
| `tests/test_mutation_anchors.py` | 它会 glob 所有 `mutation_*.py` 跑 `--check` | 提交前：`python scripts/mutation_line5_task9_unified_commit.py --check` 与 `... task5 ... --check` 都必须退 0 |

**(E) 迁移的 `seq = 0` 版本行归谁（**本 Task 不实现**）**

spec-1 §6.2 要求"迁移**必须**写 `seq=0` 的版本行"（每个有行段的 kind 一行，覆盖全部回填行），否则 T-e 的 `committed_rows == Σ n_rows` 在迁移库上**恒红**。
**但它不属于本 Task**：迁移（从 raw 重建）按 `DECISIONS` **D-09 归 spec-6 的 plan**。本 Task **只提供写入口**（`_pending_versions` 的登记 API 能接受一个显式的 `seq=0`），并在「实施中发现的问题」里记一条，**不许自己实现迁移**。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q tests/test_versions_log.py
```

**Expected:** `8 passed`

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）

> 若既有用例红：先看是不是"批量提交让 `versions.log` 多出记录"导致某个夹具的长度断言变了。**不许**放宽断言。

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py tests/test_versions_log.py tests/test_unified_commit.py \
        tests/test_batch_commit.py scripts/mutation_line5_task9_unified_commit.py
git commit -m "feat(temporality): versions.log（17B <BQII> + KIND_CODE 显式表）+ versions-by-key.tsv（有序 run / 可从 log 重建）"
```

**提交前四查**：① 全量全绿（条数按"当时基线 + 实测净增"记）；② `check_doc_references` 悬空 0；③ `git status` 白名单：本 Task **5** 个文件（`multimodel.py` / `test_versions_log.py` / `test_batch_commit.py` / `test_unified_commit.py` / `mutation_line5_task9_unified_commit.py`）+ `M DECISIONS.md` + 计划文件；④ **`python scripts/mutation_line5_task9_unified_commit.py --check` 退 0**（本 Task 重锚了 M44 ⇒ **必须跑这一条**，否则锚点坏了没人知道）。

### - [ ] **Step 5: 变异测量（提交后，一次性脚本放 `_scratch/`）**

| 变异 | 该被哪条用例杀 |
|---|---|
| `KIND_CODE` 用 `list(_Kind).index() + 1` 生成 | `test_kind_code_is_an_explicit_table…`（`follow` 会混进来 / 项数变 7） |
| 记录宽度写成 `<BQI`（少 `n_rows`） | `test_one_commit_writes_exactly_one_seventeen_byte_record` |
| `n % 17` 不校验 | `test_a_torn_record_is_refused_at_load` |
| 码不在表里时不报错 | `test_an_unknown_kind_code_is_refused_at_load` |
| TSV 按插入顺序写（不排序） | `test_versions_by_key_is_written_sorted_within_the_run` |
| 末行无 `\n` 时报 `CORRUPT` | `test_a_last_line_without_a_newline_is_dropped_not_an_error` |
| `rebuild_version_index` 直接读现存的 TSV | `test_the_key_index_can_be_rebuilt…`（字节"相同"但来源错——**这条判据只能抓"结果不同"，抓不到"抄现成"**；要抓它得在重建前把 TSV 删掉，见下） |

> ⚠️ 最后一条是**弱判据**（charter §9 原则 2 的同一类）。**加固办法**：在 `test_the_key_index_can_be_rebuilt…` 里先 `(tmp_path / "versions-by-key.tsv").unlink()`，再调 `rebuild_version_index`。**Step 1 的用例要按这个写**——若执行时发现原文没删就重建，**先补删再断言**。

---

## Task T-d: `vector_dead.log`（20 B `<IQQ`）+ 删掉 `commit.json.vector_dead`（**一笔提交，不可再拆**）

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_vector_dead_log.py`（新）、`tests/test_unified_commit.py`（改 1 条既有断言）、**`tests/test_batch_commit.py`（改 2 条既有断言）**、`scripts/mutation_line5_task9_unified_commit.py`（重锚）、`scripts/mutation_line5_task17_batch.py`（重锚）

**依赖**：**T-a**（`_pending_seq` / `born_seq` / `head` —— 全树今天 0 处）+ **T-b**（`delete_many` 的 `_begin()`、`Corrupt` 类）。⚠️ 没有 T-a 就没有 `_pending_seq`，`dead_seq` 会写成错的；没有 T-b 就没有 `_begin()` 与 `Corrupt`。

**导入**：`from sentidb.storage.segment_kind import Corrupt`（T-b 建的）。**不许**再造一个同义类——`git grep "Corrupt" src/` 今天是 **0 处**。

**spec 裁定承接：** spec-1 §4.2（**`vector_dead.log` 的契约表**：段名、20 B `<IQQ`、无文件头、进 `lengths`、**写入点 = `_append_vector` 之后且 `_commit_atomically()` 之前**、**`commit.json.vector_dead` 在 v2 删除**、v1 库读到时**容忍并当空集**）、同节「**冲突/裁定**」段（为什么必须加 `born_seq`）、`DECISIONS` **D-19**（同笔）、**D-29**（**勘误**：spec-1 §4.2 那格的"`_recover` 截到 `n//20*20`"作废，统一为"截到 `lengths`"，理由同 §6.3 已经改过的那一处）

> ⚠️ **本条与本计划其余部分的口径**：`_recover` **截到提交点里记的长度**（`lengths`），**不是**"截到 `n//20*20`"。spec-1 §4.2 那一格与 §3.2 / §6.3 冲突，已由 **D-29** 裁定；照 `n//20*20` 实现会**保留提交点之外的行** ⇒ 把还没提交的"死"记录当真 ⇒ **一条活向量被静默记成死的**。

**为什么必须同一笔（D-19）**：`commit.json.vector_dead` 一旦先删、段还没建 ⇒ **向量死行无处可查** ⇒ 同一个身份会留下两行**活的**向量行（I-MODEL 靠 `vector_dead` 才成立）；反过来先建段、不删键 ⇒ 两份真值同时写，谁算数没有裁定。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_vector_dead_log.py
"""`vector_dead.log`：向量的 (born, dead) 与"删掉 commit.json 那个数组"。

判据来源：spec-1 §4.2 的契约表 + 同节的裁定段（为什么必须有 born_seq）。
"""
import json
import struct

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm

REC = struct.Struct("<IQQ")          # row:u32 + born_seq:u64 + dead_seq:u64 = 20 B
DEAD = "vector_dead.log"


def dead_bytes(root):
    path = root / DEAD
    return path.read_bytes() if path.exists() else b""


def put_q(store, src_id, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": f"q{src_id}"}, vector=vec)


def test_overwriting_a_vector_records_born_and_dead_seq(tmp_path):
    """一条死行 = `(row, born_seq, dead_seq)`；`born_seq` 是**它生下来的那一笔**。

    错实现会写成 `(row, 0, seq)`（只记死亡方向）⇒ spec-1 §4.2 的裁定段说的那件事：
    `AS OF s` 挡得住"死在 s 之后"，**挡不住"生在 s 之后"**。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])        # 行 0，seq 1
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])        # 行 1，seq 2；行 0 死
    head = store.head
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 20, f"一条死行记录必须正好 20 B，实际 {len(raw)}"
    row, born, dead = REC.unpack(raw)
    assert (row, born, dead) == (0, 1, head)


def test_the_segment_is_tracked_and_the_array_is_gone_from_the_commit_point(tmp_path):
    """两件事必须同时成立：**新段进 `lengths`**、**旧键在提交点里消失**。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])
    store.close()

    payload = json.loads((tmp_path / "commit.json").read_text(encoding="utf-8"))
    assert "vector_dead" not in payload, f"v2 必须删掉这个键，实际还有：{sorted(payload)}"
    assert payload["lengths"][DEAD] == (tmp_path / DEAD).stat().st_size == 20


def test_deleting_an_entity_also_records_its_vector_as_dead(tmp_path):
    """`delete_many` 那条路也要写这条记录（今天它只往内存集合里塞）。

    红的样子：删完之后 `vector_dead.log` 里没有这条 —— 那么重建（或 v1 库升级）时
    这个向量会**复活**，而 `verify()` 的"同身份两行活向量"要等重开才看得见。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    store.delete_many([EntityKey("question", 9001)])
    head = store.head
    store.close()

    raw = dead_bytes(tmp_path)
    assert len(raw) == 20
    row, born, dead = REC.unpack(raw)
    assert (row, born, dead) == (0, 1, head)


def test_an_old_array_is_tolerated_as_an_empty_set(tmp_path):
    """spec-1 §4.2：v1 库读到 `vector_dead` 时**容忍并当空集**（不报错、不崩）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["vector_dead"] = [0]                     # 老库的形状
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    opened = mm.MultiModelStore(tmp_path, embedding=None)   # 不许抛
    try:
        # ⚠️ **不许用 `vector_rows`**：它是"总行数（含死行）"（`:2201-2208`），
        #    把老数组**当真**（row 0 记成死的）也还是 1 ⇒ 对"当空集 vs 当真"零分辨力
        #    （charter §9 原则 1/2 双杀）。要用 liveness 口径。
        assert len(opened.vector_live_rows()) == 1, "老数组当空集 ⇒ 那一行仍算活"
        assert opened.get_vector(EntityKey("question", 9001)) is not None
    finally:
        opened.close()


def test_a_torn_dead_record_is_refused_at_load(tmp_path):
    """`n % 20 != 0` ⇒ `CORRUPT`（加载这一侧）；`_recover` 的截断保留不动。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, [0.5, 0.6, 0.7, 0.8])
    store.close()

    path = tmp_path / DEAD
    raw = dead_bytes(tmp_path)
    path.write_bytes(raw + b"\x01\x02\x03")          # 3 B 残尾
    retarget(tmp_path, DEAD, len(raw) + 3)

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "CORRUPT" in text and DEAD in text and "3" in text


def retarget(root, name, size):
    path = root / "commit.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["lengths"][name] = size
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
```

**Run:**

```
python -m pytest -q tests/test_vector_dead_log.py
```

**Expected: FAIL（4 failed / 1 passed）**

> ⚠️ **不是 5 条全红**：第 4 条（老数组容忍）**今天是绿的** —— 它是**回归守卫**，价值在"把容忍写错成报错时它会红"。把它算进"FAIL 5 条"会让执行者以为跑错了。

| 用例 | 现在的具体错法 |
|---|---|
| `…records_born_and_dead_seq` | `assert 0 == 20`（`vector_dead.log` 不存在；今天这份信息在 `commit.json` 的数组里） |
| `…tracked_and_the_array_is_gone…` | `AssertionError: v2 必须删掉这个键，实际还有：['format_version','head','lengths','next_seq','nodes_next','vector_dead','vector_dim']` |
| `…deleting_an_entity_also_records…` | `assert 0 == 20` |
| `…old_array_is_tolerated_as_an_empty_set` | **今天是通过的**（`vector_dead=[0]` 会被读进来）⇒ 它的价值是**回归守卫**：把"容忍当空集"写错成"报错"时它会红 |
| `…torn_dead_record_is_refused…` | `Failed: DID NOT RAISE` |

### - [ ] **Step 2: 实现**

1. **常量**：`VECTOR_DEAD = "vector_dead.log"`、`_DEAD_REC = struct.Struct("<IQQ")`（实测 `calcsize == 20`）。
2. **一个统一的"记死一行向量"入口**（两处调用，**不许各写一遍**）：
   ```python
   def _kill_vector_row(self, row: int, born_seq: int) -> None:
       """把"第 `row` 行向量死在 `self._pending_seq`"追加进 `vector_dead.log`（提交之前）。"""
   ```
   - 追加前若文件大小 == 0 ⇒ **不写头**（spec-1 §4.2：**无文件头**），直接写 20 B；
   - 直接走 `self._append_bytes(VECTOR_DEAD, _DEAD_REC.pack(row, born_seq, self._pending_seq))`——它已经 `ab + flush + fsync + _note`（`multimodel.py:1845-1867`），**不要**再手工 `_note` 一次；
   - **函数内部同时 `self._pending_dead.add(row)`**：本笔刚死、还没提交的行，读侧要立刻看不见（`vector_live_rows()` 与 `_vector_readings()` 都读这个集合）。
3. **两个调用点**：
   - `_append_vector`：`old is not None` 时
     ```python
     records = self._committed_vector_records()
     # ⚠️ `old` 可能指向**本批刚追加**的行（`vector_live_rows()` 含 `_pending_vector_rows`），
     #    那些行的 ids 记录**不在提交点那一段里** ⇒ 直接索引会 IndexError。
     born = records[old]["born_seq"] if old < len(records) else self._pending_seq
     self._kill_vector_row(old, born)          # 替代今天的 self._pending_dead.add(old)
     ```
   - `delete_many`：`vec is not None` 时同理；`born_seq` 同样要按"`vec < len(records)`"取，取不到就用 `self._pending_seq`。
4. **`vectors.ids` 需要一个带 `born_seq` 的读法（**只留一个缓存槽**）**：
   - `_committed_vector_records() -> list[dict]` 是**唯一的解析者**，缓存仍放 `self._vector_ids`（`_forget_read_caches()` 已经在丢它，`:1883`）；
   - `_committed_vector_ids()` **保留**、改成从 records 派生（`EntityKey` 拼回）。
     ⚠️ **不许**给 records 另开一个没进 `_forget_read_caches()` 的缓存槽：`_append_vector` 用 `len(self._committed_vector_ids()) + len(self._pending_vector_rows)` 算行号（`:2281`），槽一漏清 ⇒ 提交后行号**重复** ⇒ 同一个行号被两行向量占用，**读到别人的向量而不报错**。这是"绿着错"，比会红的错更贵。
     ⚠️ 另：`tests/test_batch_commit.py` 的 `vec_reads` 计数器 patch 的是 `_committed_vector_ids`（`:93/:113/:335`）⇒ 保留它的名字与"每次调用算一次"的语义，别让派生把它变成零成本。
5. **提交点**：`_Committed` **去掉** `vector_dead` 字段，`to_payload()` 不再写该键；`from_payload()` **容忍**该键（读到就忽略，**不报错**——v1 库的形状）。`_commit_atomically()` 里那行 `vector_dead=…` 一并删。
6. **读侧要改两处，不是一处**：
   - `vector_live_rows()`（`:2190`）：`dead = self._committed_vector_dead() | self._pending_dead`；
   - **`_vector_readings()`（`:3054`）**：`dead = set(self._committed.vector_dead)` 也读这个字段 —— **漏了它，删字段后每一次带向量的 `verify()` 都会 `AttributeError`**（`tests/test_batch_commit.py:212`、`:373` 与所有"有向量 + verify"的用例当场全红）。
   - 两处口径**不同**：`vector_live_rows()` 含**本笔**（`_pending_dead`），`_vector_readings()` 只算**已提交**。抽一个 `_committed_vector_dead()` 给两处共用，并把这个差别写进它的 docstring。
7. **`_tracked_names()` 加 `VECTOR_DEAD`**；`_recover` **截到 `lengths`**（见承接里那条 D-29 勘误，**不是** `n//20*20`）。
8. **加载点**：`__init__` 里 **`_recover()` 之后**新增 `self._load_vector_dead()`。
   ⚠️ **原计划把这句写成"必须钉死的承重条件"，实测部分不成立，已订正**：
   - **单独**把 `_load_vector_dead()` 挪到 `_recover()` **之前**是**等价变异**（T-d 实测：12 条用例全绿）——因为读侧本来就**按 `lengths` 切片**，尾巴在切片之外，加载点先后无关。
   - **真正会红的是"早加载 + 读整份文件"这个组合**（读整份时才把 20 B 尾巴当数据），由 store 级用例守着。
   ⇒ 规则是「**按提交点那一段读**（与 `_committed_lines` 同口径），不读整份文件；`n % 20 != 0` ⇒ `Corrupt`（含文件名 + 残尾字节数）」，**不是**"加载点必须在后"。
   **不要**为加载顺序加结构断言（那会把无关的实现细节钉死，与 T-c 的 N1 同一结论）。
9. **三处 docstring 会变成假话，必须同步改**（`src/` 里"改到就核一遍"是既有纪律）：
   - `_Committed` 类 docstring 的"**三张小表**"整段（`:3525-3533`，其中 `:3530`「它是 I-MODEL 能成立的全部原因」是设计原话）⇒ 改成两张小表 + 一句"死行表搬去 `vector_dead.log`，理由见 spec-1 §4.2"；
   - `delete_many` 的步骤 2（`:1605-1606`「记进 `_pending_dead`；提交点会把它折进 `committed.vector_dead`」）；
   - `vector_live_rows()` 的 docstring（`:2170`）与注释（`:2184`）。

### - [ ] **Step 3: 重锚两个变异脚本（**同一笔**）**

| 脚本:行 | 锚的是什么（**逐字核对过**） | 怎么改 |
|---|---|---|
| `mutation_line5_task9_unified_commit.py` **`A_DEAD_FIELD`（`:180`）** | 源码 `:1898` 的 `vector_dead=set(self._committed.vector_dead) \| set(self._pending_dead),`（12 空格缩进） | 那一行**整行消失** ⇒ 该变异体（"提交点不记死行表"）改成锚新段的两行（`_kill_vector_row(...)` + `_note`），变异成 `pass` |
| 同脚本 **`A_DEAD_ADD`（`:186`）/ `A_LIVE_DEAD`（`:187`）** | `:2288-2290`（`_append_vector` 的 `_pending_dead.add(old)`）与 `:2190-2191`（`vector_live_rows` 的 `dead = set(...) \| set(...)`） | 跟着新实现重写；**变异语义不变**（仍是"死行不被记住"） |
| 同脚本 **`:293` / `:326`** | ⚠️ 这两处**不是源码行**，是 **M10 / M16 的替换文本**（`:291-294`、`:322-327`） | 重写 M10 / M16 时，替换串必须与**新的**锚点原文不同（`--check` 会查 `new != old`，`:584`）。重锚后 **M10 与 M16 的语义会合流**（都变成"死行不被记"）⇒ 要么合并成一条，要么给 M10 留一个还在的语义（例如"写了记录但**不 `_note`**"） |
| `mutation_line5_task17_batch.py` **`:92` / `:144`** | M02 的锚点行与替换行，同一句 `dead = set(...)` | 同上 |
| `mutation_line5_task17_batch.py` **`_MM_APPEND_TAIL`（`:112-114`）** | ⚠️ **计划第一版漏了这条**：M07 锚的是 `self._note(name)` 与 `def _forget_read_caches` 的**相邻性** | 把 `_kill_vector_row` 插在 `_append_bytes` 之后就会**断开相邻性** ⇒ 必须重锚（或把新方法放到 `_forget_read_caches` **之后**，见下条） |
| `mutation_line5_task17_batch.py` **`_MM_FORGET_NODES`（`:115-116`）** | M08 锚 `_forget_read_caches` 的顶部 | 在 `_forget_read_caches` 顶部加一行（丢新的死行集合）就会断 ⇒ 重锚 |

> **省事的做法（推荐）**：把 `_kill_vector_row` 定义在**`_forget_read_caches` 之后**、`_load_vector_dead` 附近，这样 `_MM_APPEND_TAIL` 的"`_note` 紧跟 `_forget_read_caches`"相邻性**不动**；只有 `_MM_FORGET_NODES` 需要重锚（因为 `_forget_read_caches` 里确实要多丢一个集合）。**但 `--check` 仍然必须在提交前跑一遍**——推论不能代替读数。
| `mutation_line5_task17_batch.py`（`:92`、`:144`） | 同上那两处 | 同上 |

**Run:** `python scripts/mutation_line5_task9_unified_commit.py --check` / `... task17_batch ... --check`
**Expected:** 两个都退 0。

### - [ ] **Step 4: 改**两个**既有文件的三处断言**

`git grep -n "vector_dead" tests/` 实测命中**两个**文件（所以"改一条"是错的）：

| 文件:行 | 今天断言什么 | 为什么必红 | 改成 |
|---|---|---|---|
| `tests/test_unified_commit.py:719` | `assert payload["vector_dead"] == []` | 键被删 ⇒ `KeyError` | `assert "vector_dead" not in payload`。⚠️ 该用例（`:709-726`）只写**一条**向量、**没有死行** ⇒ **不许**在这里断言"那条记录的三元组"（它不存在）；补 `assert "vector_dead.log" not in payload["lengths"]`（无死行时文件可以不建） |
| `tests/test_batch_commit.py:701-702` | `assert sorted(json.loads(left)["vector_dead"]) == sorted(json.loads(right)["vector_dead"])` | 同上 ⇒ `KeyError` | 删掉这两行；改比 `vector_dead.log` 的**记录数与 `(row, dead)` 集合**（批 vs 逐条的 `born` 天然不同，见下一行） |
| `tests/test_batch_commit.py:704` | `assert left == right`（**逐字节**比整个目录） | `vector_dead.log` 的字节**必然不同**：批里同一身份写两次共用一笔 `seq=S` ⇒ `(row, born=S, dead=S)`；逐条是 `(row, born=2, dead=7)`。`lengths` 相同（都 20），内容不同 | 对 `vector_dead.log` **排除逐字节比较**，改比"记录数 + `(row, dead)` 集合"；**其余文件仍逐字节**，`lengths` 的其余键仍逐键相等 |

> ⚠️ 这与 **T-c** 的 (D) 节是同一类（"随提交粒度变的文件不能逐字节比"）。累计口径：`versions.log` / `versions-by-key.tsv` / `vector_dead.log` **三个**文件都不参与"批 vs 逐条"的逐字节比较。

**Run:**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）

### - [ ] **Step 5: 提交**

```bash
git add src/sentidb/multimodel.py tests/test_vector_dead_log.py \
        tests/test_unified_commit.py tests/test_batch_commit.py \
        scripts/mutation_line5_task9_unified_commit.py scripts/mutation_line5_task17_batch.py
git commit -m "feat(temporality): vector_dead.log（20B <IQQ>，born+dead）+ 删掉 commit.json.vector_dead（同一笔）"
```

**提交前四查**：① 全量全绿（基线 + 实测净增）；② `check_doc_references` 悬空 0；③ `git status` 只剩 **6** 个文件（计划文件不算）；④ 两个变异脚本 `--check` 退 0。

### - [ ] **Step 6: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| `born_seq` 写成 0 | `…records_born_and_dead_seq` |
| `dead_seq` 写成 `next_seq`（提前 +1） | 同上 |
| 保留 `commit.json.vector_dead`（两边都写） | `…tracked_and_the_array_is_gone…` |
| `delete_many` 不写这条记录 | `…deleting_an_entity_also_records…` |
| 读到老数组时报错 | `…old_array_is_tolerated_as_an_empty_set`（**预期存活**：这是"实现正确"的守卫，不是变异目标） |
| `n % 20` 不校验 | `…torn_dead_record_is_refused…` |

**必须重跑的既有变异体**：`mutation_line5_task9_unified_commit.py`、`mutation_line5_task17_batch.py`（锚点改了）。

---

## Task T-e: `commit_format 2` 收口 —— `committed_rows` / `source_commit_seq` + `Σ n_rows` 对拍

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_commit_point.py`（新）、`tests/test_unified_commit.py`（改 2 条既有断言）、`data/mm_demo`（**重建**，见 Step 5）

**依赖**：T-a（`next_seq`/`head`）、T-c（`versions.log` 是 `committed_rows` 的**真值来源**）。

**spec 裁定承接：** spec-1 §3.2 ②（`committed_rows` 按 kind）、**②b**（**键集 = 6 个有行段的 kind，不含 `follow`**）、**②c**（`head`——**T-a 已落**）、spec-1 §6.2 末（`committed_rows[kind] == Σ n_rows`，`DECISIONS` **D-02**：**全部**版本行，不是与尾行对拍）、§13（`source_commit_seq`：建库 `0`；**每次全库重建完成后**写当时的 `head`；**不做逐提交更新**）、**§6.3 全文**（`commits.log` —— 见下面的 (0) 节）、`DECISIONS` **D-23**（`commits.log`）、**D-28**（四键分工）、**D-19**、**D-29**

**⚠️ 两条窗口必须写在承接里（否则读者会以为它们已经实现了）**：
1. **对拍是"用例级"判据，不是开库期检查**：本轮 `from_payload()` **不做** `Σ n_rows` 对拍（那要在加载时读整份 `versions.log`，代价与"开库就要快"冲突）。spec-1 §6.2 那句"不等即红"由**用例**落实。
2. **迁移库上的对拍恒红是已知窗口**：迁移必须写 `seq=0` 的版本行（spec-1 §6.2），而它按 **D-09 归 spec-6 的 plan**（T-c 的 (E) 节已写）。本轮 `committed_rows` 只看**真实提交**累加出来的那些。

**(0) `commits.log`（**D-23 把它交给本 Task，v1 的计划里漏了整段**）**

| 项 | 值 |
|---|---|
| 段名 | `commits.log`（与 `versions.log` 同目录） |
| 记录 | **16 字节** `<Qq`（`seq: u64` + `committed_at: i64` 秒级 epoch），小端，**无文件头** |
| 进 `lengths` | **进**，三处动作齐（`_tracked_names()` + 每次追加后 `_note` + `_recover` 截到 `lengths`）——与 T-c 的 `versions.log` **同一条规则**，**不是** `n//16*16`（D-29 的同一类错） |
| 写入点 | `_before_commit()` 里（**与 `versions.log` 同一批**，都在 `_fsync_pending()` 之前）；一次提交**恰好一行** |
| 可重建 | **不可**——提交时间事后推不出来 ⇒ 事实来源 |
| 基线行 | **迁移必须写 `seq = 0` 一行**（`committed_at` = 迁移那一刻的墙钟）；**归 spec-6 的 plan 写**，本 Task 只提供 `_append_commit_stamp(seq, at)` 入口 |
| **读口** | **`committed_at(seq) -> int \| None`**（**本 Task 必须给**）：T-i 要用它取"入库时间"。**只给写入口是不够的**——`_append_commit_stamp` 只会写，下游拿不到那个数 |
| 判据 | ① `seq` **严格递增**且 ⊆ `{0} ∪ 已提交 seq`；② 行数 == `_commit_atomically()` 的调用次数（`mark_rebuilt()` **不算提交**，见 Step 2 第 3 条）；③ `max(seq) == head`（`head > 0` 且未 `purge`）；④ `updated_at` 缺就报 `null`，**不许**用入库时间顶替 |

> ⚠️ 判据 ②③ 与 `mark_rebuilt()` 的口径强耦合：若重建被实现成"一次提交"，`commits.log` 会**少一行**而 `head` 多一格 ⇒ 三条判据全错。**Step 2 第 3 条把这件事钉死了。**

**为什么翻版必须排在最后**：spec-1 §3.2 要求六件事**一次做完**。`.del` 进 `lengths` 与边墓碑在 T-b、`committed_rows` 在本笔 ⇒ 早翻一次就会造出"自称 v2 却缺 v2 契约"的库。**本笔落完之后，`commit_format 2` 才算真的成立。**

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_commit_point.py
"""`commit.json` 的 v2 收口：`committed_rows`（按 kind）、`source_commit_seq`、以及 `Σ n_rows` 对拍。

判据来源：spec-1 §3.2 ②/②b/②c、§6.2 末（D-02 的口径）、§13（`source_commit_seq` 的时机）。
"""
import json
import struct

import pytest

from sentidb.identity import EntityKey, HAS_ROW
import sentidb.multimodel as mm

REC = struct.Struct("<BQII")       # versions.log 的记录
SIX = {"user", "question", "answer", "article", "pin", "comment"}


def payload(root):
    return json.loads((root / "commit.json").read_text(encoding="utf-8"))


def versions(root):
    path = root / "versions.log"
    raw = path.read_bytes() if path.exists() else b""
    return [REC.unpack_from(raw, i) for i in range(0, len(raw), 17)]


def put_q(store, src_id, title="t"):
    store.put(EntityKey("question", src_id), row={"src_id": src_id, "title": title},
              vector=[0.1, 0.2, 0.3, 0.4])


def test_committed_rows_has_exactly_the_six_row_kinds(tmp_path):
    """spec-1 §3.2 **②b**：键集 = **6 个有行段的 kind**，**不含 `follow`**。

    把 `follow` 放进去 ⇒ `Σ n_rows` 的求和域、`budget // n_kinds` 的分母、`unverified`
    三处全错（而且都不报错）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)
    store.close()

    rows = payload(tmp_path)["committed_rows"]
    assert set(rows) == SIX
    assert "follow" not in rows
    assert SIX == {k.value for k in HAS_ROW}, "键集必须与 identity.HAS_ROW 同源"


def test_committed_rows_equals_the_sum_of_version_rows(tmp_path):
    """**D-02 的对拍**：`committed_rows[kind] == Σ n_rows`（该 kind 的**全部**版本行）。

    错实现会拿"尾行"对拍 ⇒ 一批之后的第二次提交就对不上。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)
    put_q(store, 9002)
    store.close()

    sums = {}
    for code, _seq, _start, n_rows in versions(tmp_path):
        sums[mm.KIND_NAME[code]] = sums.get(mm.KIND_NAME[code], 0) + n_rows
    assert sums.get("question") == 2
    assert payload(tmp_path)["committed_rows"] == {k: sums.get(k, 0) for k in SIX}


def test_a_batch_counts_every_row_of_every_kind(tmp_path):
    """批提交里 kind 交错 ⇒ 每 kind 都要加够，且对拍仍然成立。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 7001), row={"src_id": 7001, "body_text": "x"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    rows = payload(tmp_path)["committed_rows"]
    assert rows["question"] == 2 and rows["answer"] == 1
    sums = {}
    for code, _seq, _start, n_rows in versions(tmp_path):
        sums[mm.KIND_NAME[code]] = sums.get(mm.KIND_NAME[code], 0) + n_rows
    assert rows == {k: sums.get(k, 0) for k in SIX}


def test_the_commit_point_says_format_two(tmp_path):
    """**翻版本身**：新库写 `"format_version": 2`。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)
    store.close()
    assert payload(tmp_path)["format_version"] == 2


def test_a_version_one_library_is_refused_by_name(tmp_path):
    """翻版之后：**v1 的提交点必须被拒绝**（不是"容忍着读"）。

    ⚠️ 这与 T-d 的"容忍 `vector_dead` 数组"**不矛盾**：那条守的是"**v2 提交点里**出现
    老键"（例如手写夹具）；这里守的是"`format_version` 本身不是 2"。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)
    store.close()

    path = tmp_path / "commit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["format_version"] = 1
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    with pytest.raises(ValueError) as caught:
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text and "重建" in text


def test_source_commit_seq_starts_at_zero_and_is_not_bumped_per_commit(tmp_path):
    """spec-1 §13：建库写 `0`；**不做逐提交更新**（它不是"当前 head"）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    assert payload(tmp_path)["source_commit_seq"] == 0
    put_q(store, 9001)
    put_q(store, 9002)
    store.close()
    assert payload(tmp_path)["source_commit_seq"] == 0, "逐提交更新是错的"


def test_source_commit_seq_is_written_after_a_full_rebuild(tmp_path):
    """重建完成后写当时的 `head` —— 用 `create()` + 显式 `mark_rebuilt()` 模拟一次全库重建。

    ⚠️ 真正的"从 raw 重建"按 D-09 归 **spec-6 的 plan**；本 Task 只提供写入口。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)
    head = store.head
    store.mark_rebuilt()
    store.close()
    assert payload(tmp_path)["source_commit_seq"] == head == 1


def test_commits_log_has_one_row_per_commit_and_matches_head(tmp_path):
    """**`commits.log` 是"事实来源"级的新段，必须有判据**（审查 B8：原来一条用例都没有）。

    钉 spec-1 §6.3 的四条里能判的三条：
    ① `seq` **严格递增**；② **行数 == 提交次数**（`mark_rebuilt()` **不算提交**）；
    ③ `max(seq) == head`。第 ④ 条（`updated_at` 缺则 `null`）归 T-i。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)                      # 提交 1
    put_q(store, 9002)                      # 提交 2
    store.mark_rebuilt()                    # **不是提交** ⇒ 不许让 commits.log 多一行
    head = store.head
    store.close()

    raw = (tmp_path / "commits.log").read_bytes()
    assert len(raw) % 16 == 0, "记录是 16 B"
    seqs = [struct.unpack_from("<Q", raw, i)[0] for i in range(0, len(raw), 16)]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs), f"seq 必须严格递增：{seqs}"
    assert len(seqs) == 2, f"两次提交 = 两行（mark_rebuilt 不算提交），实际 {seqs}"
    assert max(seqs) == head == 2, f"max(seq) == head，实际 max={max(seqs)} head={head}"


def test_the_three_time_axes_are_distinct_fields_not_one_borrowed_value(tmp_path):
    """spec-1 §6.3 判据 2：**三个时间轴互不相同**（入库时间不许顶替 `updated_at`）。

    ⚠️ 这条**不能用 `history_of`**（那是 T-i 的东西，T-e 不许反向依赖）⇒ 只断 T-e 自己能看见的部分：
    `committed_at(seq)` 读出来的就是 `commits.log` 里那个 `i64`，且**它不等于 payload 里的任何字段**
    （`question` 根本没有 `updated_at` 列 ⇒ 三轴不可能由同一个值填出来）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001)
    head = store.head
    stamp = store.committed_at(1)
    store.close()

    raw = (tmp_path / "commits.log").read_bytes()
    _seq, at = struct.unpack_from("<Qq", raw, 0)
    assert stamp == at, f"读口必须原样取自 commits.log，实际 {stamp} vs {at}"
    assert isinstance(stamp, int) and stamp > 0
    assert store._columns["question"] == ("src_id", "title", "created_at"), \
        "`question` 没有 `updated_at` 列 ⇒ 那个轴只能报 null"
    assert head >= 1
```

**Run:**

```
python -m pytest -q tests/test_commit_point.py
```

**Expected: FAIL（实测首跑形态见下；计划原先写的"7 failed"是数错了——Step 1 实际是 9 个 `def test_`）**

> ⚠️ **没有"1 passed"**：第 1 条在第一行 `payload(...)["committed_rows"]` 就 `KeyError`，它末尾那句 `SIX == {k.value for k in HAS_ROW}` **根本到不了**（那句只在**实现之后**才起作用——它是同源守卫，不是当下能过的用例）。

| 用例 | 现在的具体错法 |
|---|---|
| `…exactly_the_six_row_kinds` | `KeyError: 'committed_rows'` |
| `…equals_the_sum_of_version_rows` | 同上 |
| `…batch_counts_every_row…` | 同上 |
| `…says_format_two` | `assert 1 == 2` |
| `…version_one_library_is_refused_by_name` | `DID NOT RAISE`（今天 `COMMIT_FORMAT = 1`，v1 是"认识的格式"） |
| `…starts_at_zero_and_is_not_bumped…` | `KeyError: 'source_commit_seq'` |
| `…written_after_a_full_rebuild` | `AttributeError: … no attribute 'mark_rebuilt'` |

> 第 1 条里那句 `SIX == {k.value for k in HAS_ROW}` 今天**也是通过的**——它是**同源守卫**（把键集写成一个手抄的列表、而 `HAS_ROW` 变了，它会红）。

### - [ ] **Step 2: 实现**

1. `_Committed` 再加两个字段：`committed_rows: dict = field(default_factory=dict)`、`source_commit_seq: int = 0`；`to_payload()` 写它们（`committed_rows` **按 key 排序**，照 `lengths` 的样子——不然"批 vs 逐条"的字节比较将来还要踩一次），`from_payload()` 读它们。
   **两种缺省口径不同，docstring 要写清为什么**：`committed_rows` 缺键**补 0**（它是纯派生，可推）；`next_seq`/`head` 缺**报错**（T-a 的规矩：推了会撞号）。
   **`committed_rows` 多出来的 kind 要报错**（`follow` 混进来是最容易犯的错）。
2. **`_pending_versions` 的"本笔"边界（T-c 没写清，本 Task 必须钉死）**：`_commit_atomically()` 的成功清理块（`:1903-1906`）与 `_rollback()`（`:2016-2023`）**都要** `self._pending_versions.clear()`。
   ⚠️ 两个后果都真：**不清成功路径** ⇒ 第二笔把第一笔再算一遍（对拍立刻红）；**不清回滚路径** ⇒ `versions.log` 的字节被截回了、内存登记还在 ⇒ 下一笔把**回滚掉的行**也记进 `committed_rows`，于是 `committed_rows > Σ n_rows` 从此**不报错**（静默错，本 Task 的成功路径用例一条都抓不到）。
3. `_commit_atomically()`：`committed_rows` 按**本笔的 `_pending_versions` 逐条累加**（`rows[kind] = rows.get(kind, 0) + n_rows`），与 `lengths` 在**同一个 `os.replace`** 里换上去。
4. **`mark_rebuilt()`：重建**不是**一次提交**（`DECISIONS` 的"`source_commit_seq` 不是当前 head"要求如此）：
   ```python
   def mark_rebuilt(self) -> None:
       """把 `source_commit_seq` 置成当前 `head`，**不动 `next_seq` / `head`**。

       重建不是提交：它不产生新数据、不分配新 seq。若走 `_commit_atomically()`，
       `next_seq`/`head` 会各推进一格 ⇒ 出现一个**从来没有数据的 `seq`**
       ⇒ spec-1 §6.3 的判据 ②（`commits.log` 行数 == 提交次数）与 ③（`max(seq) == head`）
       在**正确实现**上红。
       """
       self._committed = dataclasses.replace(
           self._committed, source_commit_seq=self._committed.head)
       self._write_commit(self._committed)      # 只换提交点，不推进两个读数
       self._forget_read_caches()
   ```
5. **翻版**：`COMMIT_FORMAT = 2`；`from_payload()` 的版本门保持"不等于 `COMMIT_FORMAT` ⇒ `UnsupportedFormat`"（T-a 已建，**这一行是 M39 的锚点，不许改形状**）。
   **检查次序钉死**（否则 Step 3 的夹具会红在别的地方）：**版本门 → 消息里要有 `UNSUPPORTED_FORMAT` + "重建"（T-a 的 `:322` 只说"保留…再挂"，**这里点名就是版本门那一处**）→ `lengths` 的 `_check_count` → `next_seq`/`head` 的存在性 → `committed_rows` 的 kind 范围**。
6. `create()`：落第一个提交点时就带 `committed_rows = {k: 0 for k in sorted(k.value for k in HAS_ROW)}`、`source_commit_seq = 0`。
   ⚠️ **"六个"必须从 `identity.HAS_ROW` 取，不能从 `DEFAULT_SCHEMA` 取**：后者只有 **5** 个 kind（**没有 `comment`**）⇒ 从 schema 生成键集，`set(rows) == SIX` 当场红。这也正是 ②b"键集与 schema 无关"那句的落地。
   ⚠️ **不许动 `create()` 末尾那两行**（`self._write_commit(self._committed)` + `self._sync_providers()`）——它们是 `A_CREATE_COMMIT` 的锚点（`mutation_line5_task9_unified_commit.py:176-177`）。正确写法是**在 `_write_commit(...)` 之前**给 `self._committed` 赋上 `committed_rows` / `source_commit_seq`，而不是把写调用换掉。
7. **`commits.log`（见 (0) 节）**：常量 `COMMITS_LOG = "commits.log"`、`_COMMIT_REC = struct.Struct("<Qq")`；`_append_commit_stamp(seq, at)` 在 `_before_commit()` 里调（一次提交一行）；`_tracked_names()` 加它；加载点与 T-c 的 `_load_versions()` **同一处**（`_recover()` 之后）。

### - [ ] **Step 3: 改两条既有断言（**实测必红**）**

| 文件:行 | 今天断言 | 为什么红 | 改成 |
|---|---|---|---|
| `tests/test_unified_commit.py:717` | `assert payload["format_version"] == 1` | 翻版 ⇒ 2 | `== 2` |
| `tests/test_unified_commit.py:803-815`（"坏提交点"那条） | 夹具写 `{"format_version": 1, "lengths": {"x.rows": -1}}`，断言**两半**（"格式版本不认识" + "必须是 ≥0 的整数"） | 版本门先咬 ⇒ 第二半永远到不了 | 夹具改成 **`{"format_version": 2, "next_seq": 1, "head": 0, "lengths": {"x.rows": -1}}`**（⚠️ **必须补 `next_seq`/`head`**，否则 T-a 的"v2 时这两键必须有"会先炸，红在错的地方） |

### - [ ] **Step 3b: Step 1 里要**再补三条**用例（**每条都有对应的失败面**）**

| 用例 | 断言什么 | 为什么必须有 |
|---|---|---|
| `test_a_foreign_kind_in_committed_rows_is_refused` | 手写 `{**六个, "follow": 0}` 进 `commit.json` ⇒ 开库报错并点名 `follow` | 否则"多出来的 kind 要报错"这句**没有可红判据**（Step 7 那条变异杀的是**写侧**，杀不了**读侧**） |
| `test_create_writes_six_zeros` | `create()` 之后、`put` 之前读盘 ⇒ `set(committed_rows) == SIX` 且值全 `0` | 否则"`create()` 种六个 0"这句也没有判据 |
| `test_a_rolled_back_transaction_does_not_leak_into_committed_rows` | `put(..., _fail_after="vector")` 炸掉之后再 `put` 一条 ⇒ `committed_rows` 只算后一笔，且与 `Σ n_rows` 对拍成立 | 抓"`_rollback` 不清 `_pending_versions`"这个**静默错**：字节被截回了、内存登记还在 ⇒ 下一笔把回滚掉的行也记进 `committed_rows`，`committed_rows > Σ n_rows` **不报错** |

**这三条的 `Expected: FAIL`**：第 1 条 `DID NOT RAISE`；第 2 条 `KeyError: 'committed_rows'`；第 3 条 `assert 2 == 1`（把回滚掉的那行也算进去）。

### - [ ] **Step 4: 跑测试**

```
python -m pytest -q
```

**Expected:** 按"当时基线 **2242** + 实测净增"记（**实测 +16**，全在 `test_commit_point.py`；本计划的绝对条数一律作废 = Z7）。

> ⚠️ 这一格我先前写过 `+8`；实际 `def test_` 只有 **7** 个，所以"+8"要么少写了一条、要么把不存在的用例算进去了。**以 7 + 3 = 10 为准。**

### - [ ] **Step 5: 重建演示库（**盘上 13 个 v1 库从这一刻起打不开**）**

```
python scripts/make_mm_demo.py data/mm_demo --force
python -m pytest -q
```

**Expected:** 全量仍全绿（条数按基线 + 实测净增）；且 `data/mm_demo/commit.json` 的 `format_version == 2`。

> ⚠️ **其余 11 个 `build/**` 的 v1 库不重建**——它们不是测试输入（`tests/` 无一处打开它们）。README 里指向它们的命令会失效，**Step 6 要在报告里写一句**"本轮不接受 v1 库，操作者自行重建"。
> **盘上 v1 库共 13 个**（实测逐个读过 `format_version`）：`build/` **11** 个 + `data/mm_demo` **1** 个 + `_scratch/bench_mm` **1** 个。本 Task 只重建 `data/mm_demo`。

### - [ ] **Step 6: 提交**

```bash
git add src/sentidb/multimodel.py tests/test_commit_point.py tests/test_unified_commit.py
git commit -m "feat(temporality): commit_format 2 收口 —— committed_rows（6 kind）与 source_commit_seq + Σ n_rows 对拍"
```

**提交前四查**：① 全量全绿（条数按基线 + 实测净增记，**不写绝对数**）；② `check_doc_references` 悬空 0；③ `git status` 只剩本 Task 的文件——`data/mm_demo` **不会出现**（`/data/`

### - [ ] **Step 7: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| `committed_rows` 把 `follow` 也放进去 | `…exactly_the_six_row_kinds` |
| `committed_rows` 用"尾行"而不是全量求和 | `…equals_the_sum_of_version_rows` |
| 批提交里只记最后一条区间（丢了前面的） | `…batch_counts_every_row…` |
| `format_version` 仍写 1 | `…says_format_two` |
| v1 库被容忍（不报错） | `…version_one_library_is_refused_by_name` |
| 每次提交都更新 `source_commit_seq` | `…starts_at_zero_and_is_not_bumped…` |
| `mark_rebuilt()` 不写 `head`（写 `next_seq`） | `…written_after_a_full_rebuild` |

---

## Task T-f: 行级 `born_seq` / `dead_seq` 的取值 —— 区间反查 + 墓碑带 `seq`（+ 向量的 (born,dead) 对拍）

**Files:** `src/sentidb/multimodel.py`（改）、`src/sentidb/storage/row_segment.py`（改：墓碑集合 `set[int]` → `dict[int, int]`）、`tests/test_row_temporality.py`（新）

**依赖**：**T-b**（`_DEL v2` 的 `death_seq` 字段与三处写点）+ **T-c**（`versions.log` 的区间 + `versions-by-key.tsv` 的按 key 索引）+ **T-d**（`_committed_vector_records()` 与 `vector_dead.log` 的 `(row, born, dead)` 三元组）。⚠️ 先前漏了 T-d——`born` 那一半要用的 records 正是 T-d 造的。

**导入**：`from sentidb.storage.segment_kind import Corrupt`（T-b 建的）。

**spec 裁定承接：** spec-1 §4.1（行侧 `seq` = **杀死它的那一次提交的 `seq`**）、§4.2（向量侧 `(born, dead)`）、charter **H3 的翻案判据**（「`AS OF s` 下向量与行的 `(born, dead)` **逐条一致**」）。**§12-2 的判据（`AS OF 1` 读到 / `AS OF 2` 读不到）归 T-g**——本 Task 只提供**读数**。

**这一 Task 在干什么**：T-b 把 `death_seq` 的**字段**加进了墓碑，但三处调用点还在传 `0`、**内存里也没存**；T-c 把 `(kind, seq, start_row, n_rows)` 记下来了，但没有人**反查**。T-f 把两端接上，并给出第一个"跨投影一致"的判据——这是 `AS OF` 能信的前提。

### - [ ] **Step 0: 先把 `death_seq` 的**载体**造出来（**B1，这是本 Task 的地基**）

T-b **只加了参数与校验，没改集合形状**（实测 `row_segment.py:122` 是 `self._tombstones: set[int] = set()`，`_load_tombstones` 解出 `(row,)` 后只 `.add(row)`）。所以"从墓碑表里取 `death_seq`"这一步**今天没有对象**。三处一起改，缺一处就丢 seq：

| 处 | 今天 | 改成 |
|---|---|---|
| `RowSegment._tombstones` | `set[int]` | **`dict[int, int]`**（`row_id → death_seq`）；`_load_tombstones` 把解出的 `death_seq` 存进去；`tombstone(row_id, death_seq)` 写入 |
| `MultiModelStore._row_tombstones`（T-b 之后在 `multimodel.py:751`） | `dict[str, set[int]]` | **`dict[str, dict[int, int]]`**；`_forget_segments()` 抄的时候**连 seq 一起抄** |
| `_rows_of()` 的重放（**T-b 已改成 `_restore_tombstones(...)`，不再调 `tombstone()` 写盘**） | `set[int]`，**只恢复内存、不写盘** | **仍然要带 seq**：`_restore_tombstones(dict[int, int])`，**缺 seq 不许默认 0** —— 否则 `_forget_segments()` 之后 `row_dead_seq` 返回 0（内存里错，虽不写盘） |

> ⚠️ **重放这条路 T-b 已经改过，别再照旧计划写**：T-b 之前 `_rows_of` 走 `segment.tombstone(row_id)`（**会写盘**，默认 `death_seq=0` ⇒ 真会把盘上的墓碑改成 0）；T-b 已换成 `_restore_tombstones(...)`，**只恢复内存**。所以本 Task 的重点变成"**让内存台账也带 seq**"，而不是"防写盘"。

> ⚠️ 中间那一处是最容易漏的：`_forget_segments()` 会把内存墓碑抄进 `_row_tombstones`、`_rows_of()` 再拿它重放。形状不改，`death_seq` 就在"丢段 → 重开段"这条路线上**静默归零**——而那正是 `delete_many` 之后最常走的一条路。

**这一幕的用例（加进 `tests/test_row_temporality.py`）**：

```python
def test_a_tombstone_keeps_its_death_seq_across_a_segment_forget(tmp_path):
    """丢段（`_forget_segments`）之后，**内存墓碑表里的 `death_seq` 不许变成 0**。

    这条守的是 Step 0 的第三行：`_forget_segments()` 把墓碑抄进 `_row_tombstones` 时
    若仍用 `{row_id: 0}`（或 `set` 形状），`_rows_of()` 再重放就会把磁盘上的墓碑
    **改写成 0**，而 `row_dead_seq` 从此返回 0 —— 不报错、无判据。

    ⚠️ 断言选在 **`_row_tombstones`（内存台账）** 上，**不是** `row_dead_seq`：
    Step 2 第 3 条要求 `row_dead_seq` **只从已打开的段取**，而 `_forget_segments()` 会
    `_rows.clear()` ⇒ 那一刻段是关着的，`row_dead_seq` 断言会与自己的实现条互相否证。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])      # 行 0 死在 seq 2
    store._forget_segments()                             # 丢掉段对象（走到重放那条路）
    assert store._row_tombstones["question"] == {0: 2}, \
        f"丢段后内存台账必须仍带 death_seq，实际 {store._row_tombstones.get('question')!r}"
    store.close()
```

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_row_temporality.py
"""行级的 born / dead 从哪来：`versions.log` 的区间反查 + `_DEL v2` 的 `death_seq`。

判据来源：spec-1 §4.1 / §4.2；charter H3 的翻案判据（向量与行逐条一致）。
"""
from sentidb.identity import EntityKey
import sentidb.multimodel as mm


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def test_a_live_row_is_born_at_the_commit_that_wrote_it(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_born_seq("question", 0) == 1
        assert again.row_dead_seq("question", 0) is None, "活行没有 death_seq"
        # 顺带把 `version_records()` 的 `kind` 域钉死（T-c 只钉了字段名，没钉类型）
        assert again.version_records()[0].kind == "question", "kind 必须是 str（KIND_NAME 解码）"
    finally:
        again.close()


def test_an_overwritten_row_carries_the_seq_that_killed_it(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert (again.row_born_seq("question", 0), again.row_dead_seq("question", 0)) == (1, 2)
        assert again.row_born_seq("question", 1) == 2
        assert again.row_dead_seq("question", 1) is None
    finally:
        again.close()


def test_two_ranges_of_the_same_kind_are_looked_up_separately(tmp_path):
    """批里 kind 交错 ⇒ 同一 `seq` 下同 kind **两条区间**，反查要各归各的。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("answer", 7001), row={"src_id": 7001, "body_text": "x"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.3, 0.4, 0.5, 0.6]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_born_seq("question", 0) == 1
        assert again.row_born_seq("question", 1) == 1
        assert again.row_born_seq("answer", 0) == 1
    finally:
        again.close()


def test_a_wide_range_is_not_mistaken_for_the_row_number(tmp_path):
    """**宽度 ≥ 2 的区间**：把 `start_row` 当行号会在这里露馅（1 宽区间看不出差别）。

    做法：**同一个 key** 在同一笔里写两次（`put_many` 两个 `PutOp` 同 key）⇒ 两行、行号相邻、
    同 kind、同 key、同 seq ⇒ 按 T-c 的合并规则**合成一条 2 宽区间**。
    ⚠️ **不许**用"两个不同 key"造宽区间——T-c 的合并规则已收紧为"**同 kind + 同 key**"，
    不同 key 永远不合并（用了就恒红，而且那条区间在 `versions-by-key.tsv` 里也只能记一个 key）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "b"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        recs = [r for r in again.version_records() if r.kind == "question"]
        assert len(recs) == 1 and recs[0].n_rows == 2, f"同 key 相邻两行应合并成一条 2 宽区间：{recs}"
        assert recs[0].start_row == 0
        assert again.row_born_seq("question", 1) == 1, "行 1 属于这条区间，`start_row` 是 0 不是 1"
    finally:
        again.close()


def test_deleting_a_row_records_the_seq_that_killed_it(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.delete_many([EntityKey("question", 9001)])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.row_dead_seq("question", 0) == 2
    finally:
        again.close()


def test_vector_and_row_temporality_agree_row_by_row(tmp_path):
    """**charter H3 的翻案判据**：向量与行的 `(born, dead)` **逐条一致**。

    ⚠️ 对齐口径**不是**三元组（`versions.log` 没有 `src_id`、`vectors.ids` 没有行号），
    而是**按版本的序数**：对每个 `(kind, src_id)`，`versions-by-key.tsv` 给出该 key 的
    全部区间（按 `seq` 排序），`vectors.ids` 给出该 key 的全部记录（按行序），**第 k 版对第 k 条**。
    对齐键里**不许出现 born / dead**——否则断言恒真（用 born 去找 born 所在的区间）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    put_q(store, 9002, "v3", [0.9, 0.1, 0.2, 0.3])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.temporality_gaps() == (), again.temporality_gaps()
    finally:
        again.close()


def test_a_tampered_vector_born_seq_is_reported(tmp_path):
    """反向：手工改掉某条**向量**记录的 `born_seq` ⇒ 对拍必须报出来。"""
    import json

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    path = tmp_path / "vectors.ids"
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    row["born_seq"] = 99
    blob = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(blob)
    cp = tmp_path / "commit.json"
    payload = json.loads(cp.read_text(encoding="utf-8"))
    payload["lengths"]["vectors.ids"] = len(blob)
    cp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        gaps = again.temporality_gaps()
        assert gaps and "born" in " ".join(gaps), f"必须报出出生序号不一致：{gaps}"
    finally:
        again.close()


def test_a_tampered_vector_dead_seq_is_reported(tmp_path):
    """反向（**dead 那一半**）：改掉 `vector_dead.log` 里那条的 `dead_seq` ⇒ 对拍必须报。

    没有这一条，H3 的 dead 一半就只能"两边同源"地算出来 ⇒ 恒真（charter §9 原则 1）。
    """
    import struct

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    path = tmp_path / "vector_dead.log"
    raw = bytearray(path.read_bytes())
    row, born, _dead = struct.Struct("<IQQ").unpack(raw)
    raw[:] = struct.Struct("<IQQ").pack(row, born, 99)
    path.write_bytes(bytes(raw))
    # 长度不变 ⇒ 不需要 retarget

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        gaps = again.temporality_gaps()
        assert gaps and "dead" in " ".join(gaps), f"必须报出死亡序号不一致：{gaps}"
    finally:
        again.close()
```

**Run:**

```
python -m pytest -q tests/test_row_temporality.py
```

**Expected: FAIL（9 failed / 0 passed）**

| 用例 | 现在的具体错法 |
|---|---|
| `…keeps_its_death_seq_across_a_segment_forget` | `AttributeError: … no attribute 'row_dead_seq'` |
| `…live_row_is_born_at_the_commit…` | `AttributeError: … no attribute 'row_born_seq'` |
| `…overwritten_row_carries_the_seq…` | 同上 |
| `…two_ranges_of_the_same_kind…` | 同上 |
| `…wide_range_is_not_mistaken…` | 同上 |
| `…deleting_a_row_records_the_seq…` | `AttributeError: … no attribute 'row_dead_seq'` |
| `…vector_and_row_temporality_agree…` | `AttributeError: … no attribute 'temporality_gaps'` |
| `…tampered_vector_born_seq_is_reported` | 同上 |
| `…tampered_vector_dead_seq_is_reported` | 同上 |

### - [ ] **Step 2: 实现**

1. **Step 0 的三处形状改动**（见上）。
2. **区间反查**：`row_born_seq(kind, row_id) -> int` —— **先收集全部命中，再判**：
   ```python
   hits = [rec for rec in self.version_records()
           if rec.kind == kind and rec.start_row <= row_id < rec.start_row + rec.n_rows]
   if not hits:
       raise Corrupt(f"{kind} 的第 {row_id} 行没有任何版本记录覆盖（versions.log 与行段不一致）")
   if len(hits) > 1:
       raise Corrupt(f"{kind} 的第 {row_id} 行被 {len(hits)} 条区间同时覆盖："
                     f"{[(r.seq, r.start_row, r.n_rows) for r in hits]}（versions.log 坏了）")
   return hits[0].seq
   ```
   ⚠️ **不许**首命中即 `return`——那样"被两条覆盖"这个完整性检查**在代码里不存在**（原计划写了这句话却没写成代码，是最容易骗过执行者的一处）。
   ⚠️ `rec.kind` **必须是 `str`**（`KIND_NAME[code]` 解码）；T-c 没钉这一格 ⇒ 本 Task 的第一条用例顺手把它钉住。
3. **墓碑读**：`row_dead_seq(kind, row_id) -> int | None` —— **三级取数**（**原计划写"只从已打开的段取"，与同节 Step 1 的"重开库仍读得到"用例互斥，已订正**）：
   1. `self._rows.get(kind)` 有 ⇒ 用它；
   2. 否则 `{kind}.rows` **存在** ⇒ `RowSegment(path, **create=False**)` 读，读完关；
   3. 都没有 ⇒ `None`。
   **"只用已打开的段"是过度收缩**：`_rows` 只在 `_rows_of()` 里填，**重开的新 store 是空的** ⇒ 会让"重开库上 `row_dead_seq(...) == 2`"那两条用例在**正确实现上恒红**。
   ⚠️ **级 2 必须 `create=False`**：`_rows_of` 是 `RowSegment(p, create=not p.exists())`，而 `create=True` 会 **`unlink` 同名 `.del`** ⇒ 在一个没有 `kind.rows` 的库上读 `row_dead_seq("answer", 0)` 会**建出空段并删掉墓碑**。
   ⚠️ 级 1 与级 2 给出**同一个答案**（每个内存墓碑本来都已 flush 进 `.del`）⇒ 删掉级 1 **不红**，属**等价变异**，如实登记即可（不许为它加结构断言）。
4. **对拍**：`temporality_gaps() -> tuple[str, ...]`，**对齐口径是"按版本的序数"**：
   - **枚举起点 = 交集**（见下"只比较两侧都存在的 key"）；
   - 对每个 `(kind, src_id)`：用 `versions-by-key.tsv` 的索引拿该 key 的区间列表（按 `seq` 排序）⇒ `[(seq, start_row, n_rows)…]`（**用 `_sort_key(src_id)` 正算去查，不反推**——`_sort_key` 按契约不可逆，但正算是它的用途）；
   - 同一 key 在 `vectors.ids` 里的记录（按**行序**）⇒ `[(born_seq, …)…]`；死活的 `dead` 从 `vector_dead_records()` 里查；
   - **第 k 版对第 k 条**；条数不等 ⇒ 一条差异（"该 key 有 k 版但只有 m 条向量记录"）。
   - ⚠️ **只比较两侧都存在的 key（交集）**（**原计划没写，实施时裁定的**）：
     **有版本行但完全没有向量记录不算时间性差异**——那是 `verify()` 裁定①的领域（**没有文本的实体不欠向量投影**：`put_row` 写的行、没有向量投影的 `user`）。
     本函数只回答"同一个实体在行侧与向量侧的时间坐标是否一致"；**只有一侧存在的 key 无从比较**，报成差异等于把 `verify()` 的领域重报一遍，还会**误伤合法库**（在含 `put_row` 行或 `user` 的健康库上，返回值**必须**是空元组）。
   - ⚠️ **行侧 `born` 在展开区间时一次算完**（`born_by_row: dict[int,int]`），**循环里不许逐行调 `row_born_seq()`**——后者没有 `src_id` 形参、只能扫该 kind 的**全部**区间 ⇒ 审计变成 **O(行数 × 区间数)**（真库 5 万行不可用）。展开时**顺带查重**（同一行号被两条区间覆盖 ⇒ `Corrupt`），**不许**为快而丢掉这条完整性检查。
   - ⚠️ **段句柄每个 kind 只开一次**（`create=False`），循环复用、`finally` 关闭。
   - ⚠️ **不许**用 `_row_ids_of(key)` 拿行号（D-20：它走主键索引，且**死行根本不在里面**）。
   - ⚠️ **对齐键里不许出现 `born` / `dead`**——否则断言恒真。
   - 返回**差异描述元组**（空元组 = 一致）。**不许**返回布尔。
5. **`vector_dead_records() -> tuple[NamedTuple(row, born_seq, dead_seq), ...]`**：T-d 只做出了"死行集合"，**没有"死行序号"的读口**。本 Task 补它（读 `vector_dead.log` 的提交点前缀，复用 T-d 的加载点），并把它写进 T-d 的**下游**说明里（T-d 的 `_committed_vector_dead()` 仍返回 `set[int]`，别改它的签名）。
6. **1:N 的已知边界**：本轮 `vectors.ids` 一行对一行；spec-5 的 `n`（一实体 k 个 chunk）会让一个 key 有 k 条向量记录对 1 行 ⇒ 到那时本判据要改成"**该版的那一行**的 `(born,dead)` 与**它的全部 chunk 记录**逐条相等"。**本轮只写一句注释**，不改实现。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）（Step 0 的 1 条 + Step 1 的 **8** 条 = 9）

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py src/sentidb/storage/row_segment.py tests/test_row_temporality.py
git commit -m "feat(temporality): 行级 born（versions.log 区间反查）与 dead（_DEL v2 的 death_seq）+ 向量/行 (born,dead) 对拍"
```

**提交前四查**：① 全量全绿（基线 + 实测净增）；② `check_doc_references` 悬空 0；③ `git status --short` 的**允许项白名单**：本 Task 的 3 个文件 + **`M DECISIONS.md`**（D-28/D-29 那笔，**未提交**）+ 计划文件（未跟踪）。**白名单之外出现任何东西 ⇒ 停**；④ `mutation_line5_task9_unified_commit.py --check` 退 0（墓碑位置没动，只改了实参与集合形状——**证一遍**）。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| 墓碑仍传 `death_seq=0` | `…overwritten_row_carries_the_seq…`、`…deleting_a_row_records_the_seq…` |
| 区间反查用 `seq` 最大的那条 | `…an_overwritten_row_carries_the_seq_that_killed_it`（seq 1 / seq 2 两条区间，行 0 **只被 seq1 覆盖**）。⚠️ **两个区间共用同一个 seq 的夹具杀不掉它**——那是 `…two_ranges_of_the_same_kind…`，它的两条区间 `seq` 相同 |
| 反查把 `start_row` 当行号（不做区间判断） | `…a_wide_range_is_not_mistaken_for_the_row_number`（2 宽区间里行 1 的 `start_row` 是 0）。⚠️ **1 宽区间上两者等价** ⇒ 原先把归因挂在"两区间"那条上是**错的** |
| 墓碑的 `death_seq` 在"丢段重放"时丢成 0 | `…keeps_its_death_seq_across_a_segment_forget` |
| 活行返回 `0` 而不是 `None` | `…live_row_is_born_at_the_commit…` |
| `temporality_gaps()` 恒返回 `()` | `…tampered_vector_born_seq_is_reported` |
| `temporality_gaps()` 只比 `born` 不比 `dead` | 补一条"改向量 dead"的反向夹具（**Step 1 的第 6 条已经只改 born，`dead` 那半靠这条变异暴露**） |

---

## Task T-g: `read_raw` + 引擎层 `read_at(seq)` + `s = 0` 语义（**不做语法与 CLI**）

**Files:** `src/sentidb/multimodel.py`（改）、`src/sentidb/storage/graph_segment.py`（改：**边墓碑越界报错**，从 T-b 接过的那笔活）、**`src/sentidb/storage/row_segment.py`（改：新增 `read_raw`）**、`tests/test_as_of.py`（新）

**依赖**：**T-f**（`row_born_seq` / `row_dead_seq` / `vector_dead_records`）+ **T-e**（`head` 与 `commit_format 2`）。

**spec 裁定承接：** spec-1 §5（`read_raw` 的**唯一判据**：对同一 `row_id` 在墓碑前后返回**同一份字节**；它**不是**公开查询入口、**不进 CLI**）、§6.1（`AS OF` 的语义五条：缺省 = `head`；`s > head` ⇒ **报错**；`s < 0` ⇒ 报错；**`s = 0` ⇒ 回填快照、不是空**；行与向量**用同一判据**）、§12-1（**`AS OF 0 == 默认读`，逐行比对**——D-2 的唯一守卫）、§12-2（墓碑：`seq 2` 删的行，`AS OF 1` 读到、`AS OF 2`/`3` 读不到）、`DECISIONS` **D-08**（**引擎层归本 Task；`AS OF` 进语法与 CLI 归 spec-3 / spec-4 的 plan**）、**D-29**

**D-08 的边界（最容易越界的一处）**：本 Task **只做引擎层**——`read_at(seq)` 是一个 Python 方法。
**不做**：`AS OF <int>` 的解析、`--as-of` flag、`IN WINDOW` 的交互、任何 CLI 子命令。那些归 spec-3 / spec-4 的 plan，做了就是越界。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_as_of.py
"""`read_raw` 与引擎层 `read_at(seq)`。

判据来源：spec-1 §5 / §6.1 / §12-1 / §12-2；`DECISIONS` D-08（只做引擎层）。
"""
from sentidb.identity import EntityKey
import pytest

import sentidb.multimodel as mm


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def test_read_raw_returns_the_same_bytes_before_and_after_the_tombstone(tmp_path):
    """**spec-1 §5 的唯一判据**：死行字节永在，`read_raw` 绕过墓碑直接读。

    红的样子：`read_raw` 走 `get_row`/`_row_at`（它们对墓碑行返回 `None`/`{}`）⇒
    墓碑之后读到 `None` ⇒ `AS OF` 与 `HISTORY` 的机械前提不存在。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    before = store.read_raw("question", 0)
    assert before, "活行必须读得到字节"
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])       # 行 0 死
    assert store.get_row(EntityKey("question", 9001))["title"] == "v2"
    assert store.read_raw("question", 0) == before, "死行的字节必须一模一样"
    store.close()


def test_as_of_zero_on_a_new_library_is_empty(tmp_path):
    """`s = 0` ⇒ **回填快照**。**新库没有回填行** ⇒ 它必须是**空的**（不是"全看得见"、也不是报错）。

    ⚠️ **`AS OF 0 == 默认读` 这条完整判据在**新库上不该成立**：本 Task 之前的所有提交
    都是 `seq >= 1`，`seq = 0` 只留给迁移基线（spec-1 §2.2 D-2）。所以
    `BLOCKED：§12-1 的完整判据要等"有回填行的库"（迁移，按 D-09 归 spec-6 的 plan）`。
    **不许**为了让它绿而把 `born_seq > 0` 的新行也算进 `s = 0`。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # seq 1
    put_q(store, 9002, "v2", [0.5, 0.6, 0.7, 0.8])       # seq 2
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert again.read_at(0).all_keys() == (), "新库没有回填行 ⇒ s=0 是空的"
        # ⚠️ 默认读那一半**不许**用 `again.all_keys()`（store 上没这个口，见 Step 2 第 2 条）
        assert len(again.read_at(0).all_keys()) < len(again.all_rows("question")), \
            "s=0 必须严格少于默认读"
    finally:
        again.close()
```

> ⚠️ **上面那条用例的最后一个断言暴露了一个真问题，计划必须先讲清**：
> spec-1 §2.2 说 `AS OF 0` = "**版本化之前的回填快照**" = 今天的全库读；而本 Task 之前的所有 Task 都是**新库**（第一笔提交就是 `seq = 1`）。
> 所以在新库上，**"回填快照"是空的**，`AS OF 0 == 默认读` 会**不成立**——除非默认读也是空。
> ⇒ 这条判据**只能在"有回填行的库"上用**（迁移库）。**本轮没有迁移**（D-09 归 spec-6）。
> **结论：这条用例要按"有回填行"的夹具写**——即手工造一批 `seq = 0` 的行（或等 spec-6 之后的迁移库）。
> **本 Task 的正确做法**：`read_at(s)` **一律按"提交点口径"独立算**（按 `lengths` 切出已提交的那一段、用 `born_seq <= s` 过滤），
> **不许**因为 `s >= head` 就"复用默认读"——**默认读看见的是"段里现在有什么"**，而事务进行中 `head` 还没前进 ⇒ 复用会把**本批未提交的行**读出来（T-h 的 `read_committed` 才拥有"只读提交点"的语义）。
> **已实施**：`read_at` **既不复用默认读、也不吃 `s=0` 特例**，只断"新库上 `s=0` 是空的"；`AS OF 0 == 默认读` 的完整判据**登记为 `BLOCKED`，等迁移库（spec-6）**。**不许**为了让它绿而把 `seq=0` 的行算成"所有新行"。

```python
def test_a_row_deleted_at_seq_two_is_visible_at_one_and_gone_at_two_and_three(tmp_path):
    """**spec-1 §12-2**：`seq 2` 删的行 —— `AS OF 1` 读到、`AS OF 2`/`3` 读不到。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # seq 1
    store.delete_many([EntityKey("question", 9001)])     # seq 2：墓碑
    # ⚠️ **必须再写一笔**，否则 head == 2，而 `read_at(3)` 就是 `s > head`
    #    ⇒ 按同一 Task 的实现条应当**抛 ValueError** ⇒ 这条用例在**正确实现**上会红。
    put_q(store, 9002, "v3", [0.5, 0.6, 0.7, 0.8])       # seq 3 ⇒ head = 3
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        key = EntityKey("question", 9001)
        assert again.read_at(1).get_row(key) is not None, "死之前读得到"
        assert again.read_at(2).get_row(key) is None, "死那一刻起读不到"
        assert again.read_at(3).get_row(key) is None, "head=3 ⇒ 这一格是合法读数，不是越界"
    finally:
        again.close()


def test_as_of_out_of_range_is_an_error_not_an_empty_result(tmp_path):
    """`s > head` ⇒ **报错**（不是返回空）；`s < 0` ⇒ 报错。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    head = store.head
    with pytest.raises(ValueError):
        store.read_at(head + 1)
    with pytest.raises(ValueError):
        store.read_at(-1)
    store.close()


def test_vectors_use_the_same_visibility_rule_as_rows(tmp_path):
    """spec-1 §6.1 末：**两个投影用同一判据**（这是裁决③的落地）。

    红的样子：行按 `born/dead` 过滤了、向量没过滤 ⇒ `AS OF 1` 里会出现 seq 2 才追加的向量，
    于是"那条回答在 s=1 的长什么样"算出来是**未来的向量**打的分——而且没有任何判据会红。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])       # 行0 / 向量行0，seq1
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])       # 行1 / 向量行1，seq2
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        key = EntityKey("question", 9001)
        old = again.read_at(1).get_vector(key)
        new = again.get_vector(key)
        # ⚠️ **必须用 approx**：向量落盘是 float32（`_VEC_FMT = "<{dim}f"`），
        #    `0.1` 读回来是 `0.10000000149…` ⇒ 精确相等**永远 False**。
        assert old == pytest.approx([0.1, 0.2, 0.3, 0.4]), "s=1 时该看到旧向量"
        assert new == pytest.approx([0.5, 0.6, 0.7, 0.8]), "默认读看到新向量"
        assert old != new
    finally:
        again.close()


def test_an_edge_tombstone_row_out_of_range_is_refused(tmp_path):
    """从 T-b 接过的那笔活：**边墓碑的越界校验**（T-b 只对行段做了）。

    `GraphSegment(create=True)` **不清** `.del`，而 `RowSegment(create=True)` 清 ⇒
    段被重建后旧 `.del` 里的边号必然越界。
    """
    from sentidb.storage.graph_segment import GraphSegment

    path = tmp_path / "follow.edges"
    seg = GraphSegment(path, create=True)
    seg.add_edge(0, 1)
    seg.tombstone_edge(0)
    seg.close()

    del_path = path.parent / "follow.del"
    raw = del_path.read_bytes()
    del_path.write_bytes(raw + (99).to_bytes(4, "little"))     # 这个段里没有第 99 条边

    with pytest.raises(ValueError) as caught:
        GraphSegment(path)
    text = str(caught.value)
    assert "CORRUPT" in text and del_path.name in text
```

**Run:**

```
python -m pytest -q tests/test_as_of.py
```

**Expected: FAIL（6 failed / 0 passed）**

| 用例 | 现在的具体错法 |
|---|---|
| `…read_raw_returns_the_same_bytes…` | `AttributeError: … no attribute 'read_raw'` |
| `…as_of_zero_on_a_new_library_is_empty` | `AttributeError: … no attribute 'read_at'` |
| `…deleted_at_seq_two…` | 同上 |
| `…out_of_range_is_an_error…` | 同上 |
| `…vectors_use_the_same_visibility_rule…` | 同上 |
| `…edge_tombstone_row_out_of_range_is_refused` | `Failed: DID NOT RAISE`（T-b 明确把边段那半留给这里） |

### - [ ] **Step 2: 实现**

1. **`RowSegment.read_raw(row_id) -> bytes`（新公开方法，加在 `row_segment.py` 里，不是 `multimodel` 里拼）**：
   ⚠️ **实现路线必须写死成"正文只留一份"**（第二轮计划审查抓到的阻断）：**`read()` 改成**
   ```python
   def read(self, row_id: int) -> bytes | None:
       if row_id in self._tombstones:
           return None
       return self.read_raw(row_id)
   ```
   即 `read_raw()` 承载**唯一一份**「长度前缀校验 + 短读校验」正文。
   **不许**把 `read()` 的正文原样复制进 `read_raw()`：`blob = self._read_at(start + _LEN.size, ln)` / `if len(blob) != ln:`
   这两行是 **MUTR02 的锚点原文**（`scripts/mutation_line5_task4_row_segment.py`），复制后该锚点出现 **2 次**
   ⇒ `--check` 退 1 ⇒ `tests/test_mutation_anchors.py` 红 ⇒ **全量到不了绿**，而 T-g 的四查④ 只跑 task9、**抓不到它**。
   替代方案：把 `scripts/mutation_line5_task4_row_segment.py` 写进 `Files` + `git add` + 白名单并重锚。**二选一，推荐前者。**
   **同时把四查④ 改成**：`task9` **和** `task4` 都跑 `--check`。
   - **契约（一个字都不许含糊）**：返回**该行的 payload，不含那 4 B `<I` 长度前缀**。理由：spec §13 说摘要是"该版行的 **payload** 的 sha256"，而 T-i 要断 `n_bytes == len(raw)`——把前缀算进去会**多 4 字节**。
   - 越界仍抛 `IndexError`（与 `read()` 一致）；**没有 `None` 分支**（墓碑被绕过、越界抛错）。
   ⚠️ **为什么不能按原计划"`offset_of` + 直接读"**：`_read_at` 与 `_LEN` 都是私有（`row_segment.py:193/303/326`），在 `multimodel` 里拼等于**复制一份格式常量**（第二份解析器，正是本仓反复治的那条病），或者去摸私有字段（`multimodel` 至今一处都没碰过）。
   ⚠️ `multimodel.read_raw(kind, row_id)` 只做转发；**开段必须 `create=False`**——`_rows_of(kind)` 是 `create=not p.exists()`，在缺段的库上会**建出空段并 unlink 同名 `.del`**（与 T-f 的那条警告同一个坑）。
   ⚠️ T-c 里临时写的 `_read_row_ignoring_tombstones()` 返回的是**解析后的 dict**（用来取 `src_id`），而 `read_raw` 返回 **bytes** ⇒ 替换时必须写成 `json.loads(read_raw(...).decode("utf-8"))`，**不是**改个名字就行。
2. **`read_at(seq) -> 一个只读视图`**（`get_row(key)` / `get_vector(key)` / `all_keys()`）：
   ⚠️ **"与 store 同名同义"这句话是错的，已删**：store 上**只有 `all_rows(kind)`**（`:1253`），`all_keys` 全仓 0 命中。所以 **`all_keys` 只活在这个视图上**，**不许**顺手在 `MultiModelStore` 上新增一个公开口——那正是 D-08 要避免的"偷偷扩引擎面"。
   - `seq > self.head` ⇒ 抛 `ValueError`（消息含 `head` 的实际值）；`seq < 0` ⇒ 抛 `ValueError`；
   - **行可见** ⇔ `row_born_seq(kind, row_id) <= seq` 且（`row_dead_seq(...) is None` 或 `row_dead_seq(...) > seq`）；
   - **向量可见** ⇔ 同一判据（用 `vectors.ids` 的 `born_seq` 与 `vector_dead_records()` 的 `dead_seq`）——**两个投影共用同一个谓词函数**，`git grep` 只能找到一处比较逻辑；
   - ⚠️ **`seq == self.head` 时也不许"直接复用默认读"**（原计划这条捷径**已删除**）：
     事务进行中 `head` 没前进，而复用"段里现在有什么"会**把本批未提交的行读出来**，与 T-h 的"默认读只看提交点"正面冲突。
     正确做法：**按提交点的字节长度切行数**（`_committed_rows_of`，`offset_of(count) < want` **严格小于**）+ 谓词筛。
     ⚠️ 出生序号要 **`_expand_version_intervals` 一次展开成表**（每 kind 一次、随 `_forget_as_of_caches()` 失效），
     **不许逐行调 `row_born_seq()`**——后者每次扫全部版本记录 ⇒ `O(行数 × 区间数)`，实测 1500 行时点查从 0.02 s 退化到 0.19 s（约 11×）。
3. **`s = 0` 的语义**：按上面的谓词，`0` 自然把 `born_seq > 0` 的行全滤掉 ⇒ **新库是空的**（正确）；有回填行（`born_seq == 0`）的库才是"迁移快照"。**不许**为 `s = 0` 写特例。
4. **边墓碑越界**：`_load_edge_tombstones()` 现在在 `_scan()` **之前**跑 ⇒ **拆成两步**（已实施）：
   `_load_edge_tombstones()`（**只解析**，必须仍在 `_scan()` 之前——死边要先进入"幂等表跳过集合"，否则删掉的边能重复添加）；
   `_check_edge_tombstones()`（**范围校验**，放在 `_scan()` 之后、构造返回之前，报 `Corrupt`，消息含文件名 + 越界边号）。
   ⚠️ **不许照抄行段**：行段的越界用 `len(self._offsets)`。
   ⚠️ **理由要写准**（计划原来写错）：**`edge_count` 是 `fstat` 算出来的，`_scan()` 之前就有**，所以"要等 `_scan` 才知道边数"**不成立**；
   拆两步的真实原因是"**解析必须先于 `_scan`**"（死边进跳过集合）与"**范围校验是对解析结果的整体检查**"两件事性质不同。
   ⚠️ **"解析必须先于 `_scan`"这条要有杀手**：既有用例 `test_a_deleted_edge_can_be_added_back` **杀不了它**（它不重开库）。
   真正的杀手是「**删边 → `close()` → 重开 → 再 `add_edge` 同一条边**」：正确实现拿到**新边号**、`edge_count + 1`；
   把 load 挪到 `_scan` 之后 ⇒ 返回**死边号 0**、`edge_count` 不变（**静默丢弃**）。
5. **视图的 `get_row` / `get_vector` / `all_keys` 的取数口径（三条都要写死，否则必走错路）**：
   - **`all_keys() -> tuple`**：返回 `tuple`（**不是 set/list**——判据里有 `== ()`），按 `(kind, str(src_id))` 排序；遍历范围取 **`_committed.lengths` 里出现的 `<kind>.rows` 键**，**只对已存在的段 `create=False` 打开**。
     ⚠️ 两个坑都在这里：① 用 `_rows_of(kind)` 全量遍历 kind ⇒ **读动作会建出空段、并 unlink 同名 `.del`**；② 只开"已打开过的段"⇒ 重开的新对象上 `_rows` 是空的 ⇒ `all_keys()` 恒为 `()`。
   - **`get_row(key)`**：**扫段按 `PK_COLUMN` 匹配**（与 `all_rows` 同一路），**不许**走 `_row_ids_of` —— `delete_many` 提交后会 `_unindex_row`（`:1652`）**把被删行的索引项下掉**，而 `AS OF 1` 要读的正是那一行；D-20 也明禁这条口径。
   - **`get_vector(key)`**：用 `_committed_vector_records()` 里该 key 的记录（按行序）逐条按可见性谓词筛，**同样不许走 `_row_ids_of`**。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py src/sentidb/storage/graph_segment.py src/sentidb/storage/row_segment.py tests/test_as_of.py
git commit -m "feat(temporality): read_raw + 引擎层 read_at(seq)（行与向量同一判据）+ 边墓碑越界报错"
```

**提交前四查**：① 全量全绿（基线 + 实测净增）；② `check_doc_references` 悬空 0；③ `git status` 白名单：本 Task **4** 个文件（含 `storage/row_segment.py`）+ `M DECISIONS.md` + 计划文件；④ `mutation_line5_task9_unified_commit.py --check` 退 0。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| `read_raw` 走 `get_row`（墓碑行返回 `None`） | `…read_raw_returns_the_same_bytes…` |
| `read_at` 对 `s > head` 返回空集而不是报错 | `…out_of_range_is_an_error…` |
| 行按 `born/dead` 过滤、向量不过滤 | `…vectors_use_the_same_visibility_rule…` |
| `dead > s` 写成 `dead >= s` | `…deleted_at_seq_two…`（`AS OF 2` 会**读得到**那条行） |
| `s = 0` 特例成"什么都看不见"以外的空集 | `…as_of_zero_on_a_new_library_is_empty`（新库上 `s=0` 必须是空）。⚠️ **"有回填行的库"那条完整判据是 `BLOCKED`**（归 spec-6），不许拿它当杀手 |
| 边墓碑越界不报 | `…edge_tombstone_row_out_of_range_is_refused` |

---

## Task T-h: 可见性水位 —— `read_committed` / `read_uncommitted` + `uncommitted_rows`

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_visibility.py`（新）

**依赖**：**T-e**（`committed_rows` 是水位的**唯一**读数来源）。

**spec 裁定承接：** spec-1 §10.1 全文 —— **行是变长的，`lengths` 的字节数推不出行数 ⇒ 水位必须靠 `commit.json.committed_rows`**；`read_committed()` 是**默认读**、**事务进行中可用**、且**必须返回 `uncommitted_rows: n` 计数**（**不是布尔**）；`read_uncommitted()` 是**显式入口**——⚠️ **本轮登记：`src/` 里没有内部调用者**（写路径仍直接用 `vector_live_rows()` / 三张增量表，见本 Task 末尾的实施记录）；**公开读不许抛错**（抛错会打断每一条带向量的 `put`）。

> ⚠️ **「公开读不许抛错」有且只有一个例外：结构性损坏**（**实施时补的裁定**，已登记为
> `DECISIONS.md` **D-44**）。
> 「事务进行中」**不是**抛错的理由——那是水位算术的事，照算、报计数；
> 但**已提交的墓碑字节读不到**（整份缺失 / 短于提交长度 / 长度落记录中间 / 族头不对）时，**读口无法判断"这行是死是活"** ⇒
> **不许用"当空集"（静默复活）或"内存旧集合"（陈旧状态编答案）糊过去**，**必须 `Corrupt`**。
> 这条对**三个读口一视同仁**：`read_committed()`、`get_row()`、**`read_uncommitted()`**（显式入口 `src/` 零调用者**不是**可以编答案的理由）。
> 实现上**只在共用入口判一次**（`_read_state()` 里开段之前过一道形状门），**不许**在每个读口各写一遍。

**这一 Task 在修什么**：今天"本批写了什么"靠在读路径里**到处混用** `_pending_*` 三张增量表来猜（`vector_live_rows` / `_all_vector_ids` / `_row_ids_of` 各自混一点）。spec §10.1 要的是**一个显式开关 + 一个计数**：默认读**只看提交点**，内部写路径**显式**要求"含本批"。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_visibility.py
"""可见性水位：默认读只看提交点；本批的行由 `uncommitted_rows` 报出来。

判据来源：spec-1 §10.1（`lengths` 推不出行数 ⇒ 水位靠 `committed_rows`；必须报计数；公开读不许抛错）。
"""
from sentidb.identity import EntityKey
import pytest

import sentidb.multimodel as mm


class _Stop(Exception):
    """在中途把事务停住用的哨兵。"""


def put_q(store, src_id, title, vec, *, pause=False):
    """写一条 question。

    ⚠️ `pause=True` 是**这组用例的命门**：`_before_commit(pause)` 只在 `pause` 为真时
    才 `time.sleep(300)`（`multimodel.py:1814-1822`），而 `put` 的默认是 `False`。
    不传它 ⇒ 我们换掉的 `sleep` **一次都不会被调用** ⇒ 哨兵永不抛 ⇒
    5 条用例里 4 条会红成 `DID NOT RAISE`，而**不是**原本写的 `AttributeError`。
    **只有"在飞的那一笔"能传**：给夹具第一条"已提交"的 put 也传上，会真睡 300 秒。
    """
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec,
              _pause_before_commit=pause)


def test_the_committed_read_does_not_see_this_batch_and_reports_the_count(tmp_path, monkeypatch):
    """**核心判据**：事务进行中，`read_committed()` **看不到本批的行**，且**报出计数**。

    红的样子：① 看得到（今天的读路径会混 `_pending_*`）⇒ D3 复发；
              ② 报布尔（`True/False`）⇒ 到不了结果列表（spec §10.1 明写"不是布尔"）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])      # 已提交一行

    seen = {}

    def _observe(_seconds):
        # 此刻：新的一行已追加、提交点**还没翻**
        state = store.read_committed()
        seen["keys"] = list(state.keys())
        seen["uncommitted"] = state.uncommitted_rows
        raise _Stop

    monkeypatch.setattr(mm.time, "sleep", _observe)
    with pytest.raises(_Stop):
        put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
    store.close()

    assert EntityKey("question", 9002) not in seen["keys"], "默认读不许看见本批的行"
    assert EntityKey("question", 9001) in seen["keys"], "已提交的行必须看得见"
    assert isinstance(seen["uncommitted"], int) and not isinstance(seen["uncommitted"], bool)
    assert seen["uncommitted"] == 1, f"本批追加了 1 行，实际报 {seen['uncommitted']}"


def test_the_explicit_uncommitted_read_sees_this_batch(tmp_path):
    """`read_uncommitted()` 是**显式**入口：它**要**看得到本批（内部写路径靠它）。

    红的样子：两个入口返回同一份东西 ⇒ "显式"没意义，而写路径会拿到一个看不见自己刚写的行的库。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])

    seen = {}

    def _observe(_seconds):
        seen["committed"] = list(store.read_committed().keys())
        seen["uncommitted"] = list(store.read_uncommitted().keys())
        raise _Stop

    import sentidb.multimodel as _mm
    original = _mm.time.sleep
    _mm.time.sleep = _observe
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
        _mm.time.sleep = original
        store.close()
    finally:
        _mm.time.sleep = original

    assert EntityKey("question", 9001) in seen["committed"]
    assert EntityKey("question", 9002) not in seen["committed"]
    assert EntityKey("question", 9002) in seen["uncommitted"], "显式入口必须看得见本批"


def test_the_default_read_never_raises_during_a_write(tmp_path):
    """spec-1 §10.1：**公开读不许抛错**——抛错会打断每一条带向量的 `put`。

    红的样子：事务中途 `read_committed()` 抛 `RuntimeError`（"事务进行中不可读"）。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "committed", [0.1, 0.2, 0.3, 0.4])

    def _observe(_seconds):
        state = store.read_committed()          # 不许抛
        assert state.uncommitted_rows >= 0
        raise _Stop

    import sentidb.multimodel as _mm
    original = _mm.time.sleep
    _mm.time.sleep = _observe
    try:
        with pytest.raises(_Stop):
            put_q(store, 9002, "in-flight", [0.5, 0.6, 0.7, 0.8], pause=True)
    finally:
        _mm.time.sleep = original
        store.close()


def test_the_watermark_returns_to_zero_after_the_commit(tmp_path):
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    assert store.read_committed().uncommitted_rows == 0
    store.close()


def test_the_count_uses_committed_rows_not_byte_lengths(tmp_path):
    """spec-1 §10.1 的**理由本身**：行是变长的 ⇒ 字节数推不出行数。

    做法：写一行**很长**的行与一行**很短**的行，两批的字节增量差很多，
    而 `uncommitted_rows` 必须都报 1。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    seen = {}

    def _observe(_seconds):
        seen["n"] = store.read_committed().uncommitted_rows
        raise _Stop

    import sentidb.multimodel as _mm
    original = _mm.time.sleep
    _mm.time.sleep = _observe
    try:
        with pytest.raises(_Stop):
            store.put(EntityKey("question", 9001),
                      row={"src_id": 9001, "title": "x" * 5000},   # 一行很长
                      vector=[0.1, 0.2, 0.3, 0.4],
                      _pause_before_commit=True)                    # ← 命门，见 put_q 的注释
    finally:
        _mm.time.sleep = original
        store.close()
    assert seen["n"] == 1, "行数不能按字节推"
```

**Run:**

```
python -m pytest -q tests/test_visibility.py
```

**Expected: FAIL（5 failed / 0 passed）** —— 但**红的形态不是一种**（下表是第二轮审查**实跑**出来的，不是推的）：

| 用例 | 现在的具体错法 |
|---|---|
| `…does_not_see_this_batch_and_reports_the_count` | `Failed: DID NOT RAISE <_Stop>`（`read_committed` 还不存在，但哨兵在 `_observe` 里，走不到 ⇒ **先红在"没停住"**） |
| `…explicit_uncommitted_read_sees_this_batch` | `Failed: DID NOT RAISE <_Stop>` |
| `…default_read_never_raises_during_a_write` | `Failed: DID NOT RAISE <_Stop>` |
| `…watermark_returns_to_zero_after_the_commit` | `AttributeError: … no attribute 'read_committed'`（**唯一一条**真的红在缺属性上——它不在事务里跑） |
| `…count_uses_committed_rows_not_byte_lengths` | `Failed: DID NOT RAISE <_Stop>` |

> ⚠️ **这 4 条 `DID NOT RAISE` 就是第二轮审查抓到的那个洞**：`put` 没传 `_pause_before_commit=True` ⇒ `time.sleep` 不被调用 ⇒ 钩子形同虚设。**修好之后**（Step 1 的两个 `pause=True`）它们才该红在 `AttributeError` 上。
> **执行时先跑一次、把 4 条 `DID NOT RAISE` 贴进报告，再改实现**——这正是"先在未实现的树上跑一次"的用处：它证明夹具真的走到了那一步。
> 该审查者另外**实测过**：补上 `pause=True` 并给一版参考实现 ⇒ **`5 passed`（1.32s）**，说明目标状态可达。

### - [ ] **Step 2: 实现**

1. **一个只读视图类型**（`ReadState` 或同类）：
   - `keys() -> tuple[EntityKey, ...]`：**只看提交点**（`_committed.lengths` 切出来的那一段），按 `(kind, str(src_id))` 稳定排序；
   - **`uncommitted_rows: int` 的口径钉到 T-e 的数上**（这是 spec §10.1 那句"水位必须靠 `committed_rows`"的唯一载体）：
     ```
     uncommitted_rows = Σ_kind ( rows_in(kind) − committed_rows[kind] )
     ```
     它同时**恒等于** `Σ _pending_versions[].n_rows` —— 那正是 T-e 的 `Σ n_rows` 对拍；两种算法给出**同一个数**，**不许相加**（它们是同一批行的两个视图，加了两倍）。
     ⚠️ **不许**用 `lengths` 的字节差算（行是变长的，spec §10.1 的理由本身）。
     ⚠️ **计数域只算行段记录**：`put` = 1；`put_many` 里每个 `PutOp`/`RowOp` = 1、`EdgeOp` = 0；**向量行不算**。
     ⚠️ `rows_in(kind)` 的遍历范围取 **`_committed.lengths` 里出现的 `<kind>.rows` 键**——按 kind 全量遍历会**建出空段并 unlink 同名 `.del`**（T-f/T-g 都记过这个坑）。
2. **`read_committed()`**：默认读。**事务进行中必须可用且不抛错**；本批的行**不出现在 `keys()` 里**，但数量报进 `uncommitted_rows`。
   ⚠️ **`keys()` 还有墓碑那半边**：H1③ 把**墓碑写点也挪到了提交之前** ⇒ `delete_many` 之后、提交之前，`seg.is_tombstoned()` 会**含本批未提交的墓碑**。所以"默认读只看提交点"这句话对**墓碑**也成立 ⇒ 数墓碑前先按 `lengths['<kind>.rows.del']` **截断**再数。
   ⚠️ **这条规则要用到行级，不止 `keys()` 的计数**（**实施时补的**）：同 key 覆盖 + 事务中，未提交的墓碑会让**已提交的行**在单独读取里消失（**幽灵删除**）⇒ `get_row` 的"这行死没死"判据**也必须**只看落在 `lengths['<kind>.rows.del']` **之内**的墓碑；被未提交墓碑遮住的行，要用 `read_raw` 取**提交点那一版**。
   ⚠️ **三个读口共用同一道形状门**（`_check_committed_tombstones_readable`，在 `_read_state()` 里、开段之前判一次）：存在性 / `size < want` / `want < 4` / `want` 落记录中间 / 前 4 B 族头。**活行只付 O(1)**（`stat` + 4 B 头），整份读 `.del` 只在墓碑路径。
   ⚠️ `delete_many` 今天**没有 pause 钩子** ⇒ 那一格要么加钩子加用例，要么显式记"**无判据**，留给谁"——**不许**默默跳过。**（实施时裁定：加钩子 + 用例，逃生口不许用。）**
3. **`read_uncommitted()`**：显式入口，**含本批**。但**不许**把"读辅助函数"也划成写路径——第二轮审查指出我原先把三个东西混了：
   - `_append_vector` 是**真写路径**（要在追加前看见本批那一行）。⚠️ **本轮登记（F11）：它的 `live` 仍走 `vector_live_rows()`，没有改成"显式调 `read_uncommitted()`"**——`read_uncommitted()` 会为一次追加去解析全部行段，而 `vector_live_rows()` 有增量缓存（这是 B3 修过的 O(N²)）。⇒ `read_uncommitted()` 本轮是**显式 API、零内部调用者**，如实登记在 spec-1 §10.1 与本 Task 的实施记录里；**不是**"删除增量表"；
   - `_row_ids_of` 是 **`get_row` 的取数函数**，也是 `put_row`/`put`/`delete_many` 的旧行来源 ⇒ **用显式形参但必须带默认值 `True`**：
     ```python
     def _row_ids_of(self, key, *, include_pending: bool = True) -> list[int]:
     ```
     **只有** `get_row` 传 `False`；三处写路径（`_write_entity` / `_write_row_only` / `delete_many`）**一字不动**。
     ⚠️ **默认值不许省**（第二轮计划审查抓到的阻断）：`_write_row_only` 里的 `old_ids = self._row_ids_of(key)` 那一行
     **逐字**落在 `scripts/mutation_line5_task5_multimodel.py` 的 **MUTM06 锚点**里 ⇒ 改签名成无默认值会让该锚点出现 **0 次**
     ⇒ `--check` 退 1 ⇒ `test_mutation_anchors` 红 ⇒ 全量到不了绿；而 T-h 的四查④ 白名单只许 2 个文件。
     **带默认值 ⇒ 那三行一个字都不用改**，锚点自然仍新鲜。四查④ 也要把 `task5` 一起跑 `--check`。
   - `vector_live_rows` 被 `get_vector` 与投影 `keys/contains` 用 ⇒ **保持现状**，不改它的语义。
   ⚠️ 照原文"三个都改成显式调 `read_uncommitted()`"会让**公开读看见本批**，与"默认读只看提交点"正好相反。
   ⚠️ **不许**把现有内部调用点全部改掉就完事：`_append_vector` **必须**看得见本批刚追加的行（否则同一身份在一批里写两次会留下两行活行——`spec-1` / Task 17 的既有裁定）。⚠️ **但"必须看得见"不等于"必须走 `read_uncommitted()`"**：`vector_live_rows()` 的增量缓存同样满足它，且便宜一个数量级 ⇒ 本轮按上面那条登记办（**显式 API、无内部调用者**），不许拿"没人用"当编答案的理由，也不许为了"有人用"把它塞进热路径。
4. `verify()` 的 `unverified` / 覆盖率口径**不动**（归 spec-2）。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py tests/test_visibility.py
git commit -m "feat(temporality): 可见性水位 —— read_committed（默认，报 uncommitted_rows 计数）/ read_uncommitted（显式）"
```

**提交前四查**：① 全量全绿（基线 + 实测净增）；② `check_doc_references` 悬空 0；③ `git status` 白名单：本 Task 2 个文件 + `M DECISIONS.md` + 计划文件；④ `mutation_line5_task9_unified_commit.py --check` 退 0。

### T-h 实施记录（2026-10-31，F11）

**`read_uncommitted()` 本轮是显式 API、`src/` 里零内部调用者——这是登记过的选择，不是漏接线。**

1. **它是什么**：两个可见性读口之一（`read_committed()` 的成对入口），走**同一份**
   `_read_state()`（差别只有 `include_pending`），因此继承**同一道**形状门与同一条
   `Corrupt` 口径。判据在 `tests/test_visibility.py`，两条读口一起断。
2. **为什么写路径没有改用它**：`_append_vector()` 追加前要读"原来那一行"，现有实现走
   `vector_live_rows()`（带增量缓存，B3 修过 O(N²)）。`read_uncommitted()` 会为一次追加
   **解析全部行段**——把它接进热路径是性能回归，不是接线。
3. **为什么不能只留一句 docstring**：spec-1 §10.1 原文写的是"内部写路径用它"。
   本轮把这句话**改成了如实登记**（"显式 API、无内部调用者"），并保留它的读口判据——
   否则 spec 在描述一个不存在的调用关系，下一个读的人会以为"只读"是它被删掉的原因。
4. **不许做的两件事**：① 不许为了让"有人用"而把它塞进 `_append_vector` 热路径；
   ② 不许因此放宽它的判据（"暂时没人用"不是它可以编答案、少返回、返回负数的理由）。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| `read_committed()` 混进 `_pending_*`（看得见本批） | `…does_not_see_this_batch…` |
| `uncommitted_rows` 返回布尔 | 同上（`isinstance(…, bool)` 断言） |
| 用 `lengths` 的字节差算行数 | `…count_uses_committed_rows_not_byte_lengths` |
| 事务中途抛错 | `…default_read_never_raises_during_a_write` |
| 两个入口返回同一份 | `…explicit_uncommitted_read_sees_this_batch` |

---

## Task T-i: `mm-history` —— `HISTORY OF <key>` 的版本序列 + 六处清单

**Files:** `src/sentidb/multimodel.py`（改：`history_of`）、`src/sentidb/cli.py`（改：新子命令 + **六处**）、`tests/test_history.py`（新）、`tests/test_cli.py`（改：硬清单 + `without_embedding` 期望集）

**依赖**：**T-c**（`versions.log` + `versions-by-key.tsv`）+ **T-e**（`commits.log` 的读口 `committed_at(seq)`）+ **T-f**（`row_dead_seq`）+ **T-g**（`read_raw`）。⚠️ **四个都要写**：只写 T-c + T-g 读起来像"不用等 T-e/T-f"，而正文实际用到它们（审查指出过）。

**spec 裁定承接：** spec-1 §6.2（输出**版本序列**：每条 `(seq, 内容摘要, 墓碑状态, 应用时间三件套)`；**内容摘要 = `{kind, src_id, 该版行的 payload 的 sha256, n_bytes}`，不吐正文**——正文由 `read_raw` 另取）、§7（**能报的报、缺的记 `null`**，并**显式声明覆盖**：`users` 零时间列、`comments` 无 `updated_at` ⇒ 三条齐的只有 22%）、`DECISIONS` **D-13**（`mm-history` **没有** `--embedding` ⇒ 会落进 `without_embedding` ⇒ **必须同时出现在 epilog 第一段**）、**D-22**（`mm-` = 不操作 doc 库）、**D-26**（`mm-search` 不新增）

**演示前提（spec §6.2 末）**：第一次演示必须钉在"**只装过一次**"的库上——否则 D8（`put` 字节不幂等）会让全库实体各多一条"某日被改过"的假版本。
**已核（数字）**：`build/mm_real_v3/mm` 的 `user.rows` 恰好 **126,308** 条记录、六张行段合计 **210,074**，与 charter 的用户数 / 实体数**完全对上** ⇒ "只装过一次"这个证据是真的。
**但它不能当 pytest 夹具**（第二轮审查指出，三条硬理由）：
1. 它的 `commit.json` 是 **`format_version: 1`**，而本计划的 T-e 把版本门改成"不等于 2 ⇒ `UnsupportedFormat`"，并明确**其余 `build/**` 的 v1 库不重建** ⇒ **T-i 时它打不开**；
2. `build/` 在 `.gitignore` ⇒ 干净检出 / CI 上**根本没有这个目录**；
3. `tests/` 里**一处都没有**打开它。

⇒ **测试一律 `tmp_path`**。要从真库演示，写成**手工步骤**（不进 pytest），并注明"须先用迁移把它重建为 v2；而迁移的 `seq=0` 版本行归 **spec-6**" ⇒ 这一格标 **`BLOCKED·归 spec-6 的 plan`**。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_history.py
"""`HISTORY OF <key>`：版本序列、内容摘要、墓碑状态、时间三件套。

判据来源：spec-1 §6.2 / §7；`DECISIONS` D-13（epilog 第一段）。
"""
import hashlib
import json

from sentidb.identity import EntityKey
import sentidb.multimodel as mm


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def test_history_lists_every_version_with_seq_and_digest(tmp_path):
    """三个 seq 三个值 ⇒ 三版；每版带 `seq` 与**摘要**（不吐正文）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    put_q(store, 9001, "v3", [0.9, 0.1, 0.2, 0.3])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        versions = again.history_of(EntityKey("question", 9001))
        assert [v.seq for v in versions] == [1, 2, 3], "按 seq 升序、一版一条"
        assert all(v.digest and v.n_bytes > 0 for v in versions)
        # ⚠️ **不许用 `not hasattr(v,"title")`**：那只挡得住"字段名恰好叫 title"这一种写法，
        #    把整条 payload 塞进 `.payload`/`.row`/`__repr__`、或把正文拼进摘要，它照样绿（charter §9-2）。
        #    改成钉两件事：**字段集相等** + **正文串不出现在序列化结果里**。
        import dataclasses
        assert {f.name for f in dataclasses.fields(versions[0])} == {
            "seq", "kind", "src_id", "digest", "n_bytes",
            "dead_seq", "created_at", "updated_at", "committed_at"}
        blob = json.dumps([dataclasses.asdict(v) for v in versions], ensure_ascii=False)
        assert "v1" not in blob and "v2" not in blob and "v3" not in blob, \
            "摘要**不许**吐正文（正文只能由 read_raw 另取）"
    finally:
        again.close()


def test_the_digest_is_the_payload_sha256(tmp_path):
    """spec-1 §13：摘要 = `payload` 的 sha256 ⇒ **可复算**。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        v = again.history_of(EntityKey("question", 9001))[0]
        raw = again.read_raw("question", 0)               # T-g
        assert v.digest == hashlib.sha256(raw).hexdigest()
        assert v.n_bytes == len(raw)
    finally:
        again.close()


def test_a_deleted_version_is_marked_dead(tmp_path):
    """墓碑状态：被后续版本换掉的那一版要标出来（`dead_seq` 非 `None`）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        vs = again.history_of(EntityKey("question", 9001))
        assert (vs[0].dead_seq, vs[1].dead_seq) == (2, None)
    finally:
        again.close()


def test_missing_time_axes_are_null_not_invented(tmp_path):
    """spec-1 §7：**缺的记 `null`**。`question` 没有 `updated_at` ⇒ 它必须是 `None`。

    红的样子：用入库时间（`commits.log`）去顶替 `updated_at`——那两件事问的不是一回事。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        v = again.history_of(EntityKey("question", 9001))[0]
        assert v.updated_at is None, "平台没给就是 null，不许用入库时间顶替"
        assert v.committed_at is not None, "入库时间（commits.log）是另一个读数，必须有"
    finally:
        again.close()


def test_two_entities_of_the_same_kind_in_one_batch_each_get_one_version(tmp_path):
    """**第二条审查的 B-3**：同一笔里两个**不同实体** ⇒ **各一版**，不许被合并成一条区间。

    `versions-by-key.tsv` 是**一行一个区间、只带一个 `src_id`**。若 T-c 的合并规则允许跨 key，
    这条 2 宽区间只能写其中一个 `src_id` ⇒ **另一个 key 凭空少一版**，而没有任何判据抓得到。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.put_many([
        mm.PutOp(EntityKey("question", 9001), row={"src_id": 9001, "title": "a"},
                 vector=[0.1, 0.2, 0.3, 0.4]),
        mm.PutOp(EntityKey("question", 9002), row={"src_id": 9002, "title": "b"},
                 vector=[0.2, 0.3, 0.4, 0.5]),
    ])
    store.close()

    again = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        a = again.history_of(EntityKey("question", 9001))
        b = again.history_of(EntityKey("question", 9002))
        assert len(a) == 1 and len(b) == 1, f"两个实体各一版，实际 a={len(a)} b={len(b)}"
        assert (a[0].src_id, b[0].src_id) == (9001, 9002)
        assert a[0].digest != b[0].digest, "两版正文不同 ⇒ 摘要必须不同"
    finally:
        again.close()


def test_mm_history_runs_from_the_cli_and_does_not_print_the_body(tmp_path, capsys):
    """**CLI 交付物必须有判据**：六处清单只验"名字在不在"，**不验这条命令跑不跑、印什么**。

    红的样子：handler 直接 `return 0` ⇒ 六处全绿、这条红（打印里既没有 `seq` 也没有 digest）。
    """
    import sentidb.cli as cli

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    put_q(store, 9001, "v2", [0.5, 0.6, 0.7, 0.8])
    store.close()

    code = cli.main(["mm-history", "question", "9001", "--store", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "1" in out and "2" in out, "两版的 seq 要出现在输出里"
    assert "v1" not in out and "v2" not in out, "**正文不许出现在 CLI 输出里**"
```

**Run:** `python -m pytest -q tests/test_history.py`
**Expected: FAIL（6 failed / 0 passed）** —— 4 条 `AttributeError: no attribute 'history_of'` + 2 条（本轮补的 `<kind>` 用例与 CLI 用例）同样红在缺方法/缺命令上。

> ⚠️ **计数口径**：从本轮起，各 Task 的"全量条数"只作**参考**——真正的验收是
> "**当时基线 + 本 Task 的净增**"，且**每次提交前现跑一次**。下面 T-j / T-k / T-l 的数字
> 都是按写作时的链算的，**执行时以实测为准**（这条是我在 T-i 补了两条用例之后加的，
> 因为补一处就会让后面整条链位移）。

### - [ ] **Step 2: 实现（引擎层 + CLI 六处）**

1. **`history_of(key) -> tuple[VersionView, ...]`**，`VersionView` 的**字段表写死**（spec-1 §6.2 的"四字段" + §7 的"三时间轴"，一个不能少）：
   ```python
   @dataclass(frozen=True)
   class VersionView:
       seq: int                      # 这一版的提交号
       kind: str                     # 摘要第 1 项
       src_id: Any                   # 摘要第 2 项（与 EntityKey.src_id 同型）
       digest: str                   # 摘要第 3 项：payload 的 sha256（hex，不含 4 B 长度前缀）
       n_bytes: int                  # 摘要第 4 项：payload 的字节数
       dead_seq: int | None          # 墓碑状态（活版为 None）
       created_at: str | None        # 应用时间三件套（缺 ⇒ None）
       updated_at: str | None
       committed_at: int | None      # 入库时间（来自 commits.log，epoch 秒）
   ```
   - **摘要就是前 4 项**（`kind` / `src_id` / `digest` / `n_bytes`，spec §13 原文）；
   - 区间用 **T-c 的 `versions-by-key.tsv` 索引**按该 key 取（`_sort_key(src_id)` **正算**去查，不反推），按 `seq` 升序；
   - ⚠️ **`n_rows > 1` 的区间必须展开成 N 版**（审查指出这一格原先没定）：同一个 key 在同一笔里写两次（T-c 收紧成"同 key"合并之后，这是**唯一**能产生宽区间的形状）⇒ TSV 里是**一行 `n_rows=2`**，而 `HISTORY` 要吐 **2 条**（`seq` 相同、`digest` 不同）。**不许**只吐 1 条（那会静默丢掉一版），也不许把两版合成一条（摘要对不上）。判据：`test_a_wide_range_is_not_mistaken_for_the_row_number` 的库上 `len(history_of(key)) == 2`。
   - `read_raw` 取字节算 `sha256`/`n_bytes`（**不含前缀**，见 T-g 的契约）；
   - 墓碑状态用 **T-f 的 `row_dead_seq`**；`created_at`/`updated_at` 从 payload 取（缺 ⇒ `None`）；`committed_at` 从 **T-e 的 `committed_at(seq)`** 取（读口见 T-e 的 (0) 节）。
2. **CLI `mm-history`**（**只挂 `--store`**，`--embedding` **不要**加）：
   ```
   mm-history <kind> <src_id> --store <dir>
   ```
   ⚠️ **`--app-db` 本 Task 不加**（`BLOCKED·归角色/工作区 plan`）：spec-4 §6.1 的库域表确实把 `mm-history` 标成 `--store ✓ / --app-db ✓`，但**本计划里没有 `app.db`、没有 session、没有任何会读它的代码** ⇒ 加进去就是 spec-4 §6.1 自己点名的那个洞（"给一条 doc 命令挂个没人读的 `--app-db` 也能过"）。承接里写死这句，等角色/工作区 plan 落地时再补。
   ⚠️ **`--store` 必须"已存在"才算数**：`MultiModelStore.__init__` 会 `self.path.mkdir(parents=True, exist_ok=True)`（`multimodel.py:671`）⇒ 打错的路径会**静默建一个空目录**，然后 `history_of` 返回空序列、退出码 0（"查无此库"变成"零版本"）。必须先探 `schema.json` + `commit.json` 都在，否则**非零退出**。
   ⚠️ **具体退出码数字（`BUSY=2` / `USAGE=3` / `UNSUPPORTED_FORMAT=5`）整体归 spec-3 的 plan**——`cli.py` 今天**没有任何退出码映射**（`:2961-2966` 一律 `return 1`），本计划两个 Task（T-i 与 T-j）都不许各说一套。**本 Task 的判据只断"非零 + 消息里有可辨识的词"，不钉数字。**
   输出**人可读的表格 + 一行 JSON**（后者给判据用：`{"versions": [...]}`）。
3. **六处清单全部同步**（`spec-3 §10`；漏一处必红）：
   - ① `add_parser` 注册表 **+ `set_defaults(handler=_cmd_mm_history)`**（**漏了 handler，`main()` 会走"缺少子命令"分支、退出码 1**）；
   - ② `main()` 的"可用：…"；
   - ③ 模块 docstring：**不只是改数字"十九"→"二十"**——`test_cli.py:2483` 是 `{name for name in names if name in doc} == names` ⇒ **"mm-history" 这个串必须真的出现在 docstring 里**（放"不需要 Embedding"那一段最自然）；
   - ④ epilog 的两段——⚠️ **`mm-history` 没有 `--embedding`** ⇒ 它落进 `without_embedding` ⇒ **必须出现在 epilog 第一段**（D-13 的原例就是它）；
   - ⑤ `without_embedding` 的计算源是**参数表**，但 `test_cli.py` 里的**期望集是手写的** ⇒ 加 `mm-history`；
   - ⑥ `test_cli.py` 的 `names` 硬清单。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）（Step 1 现在是 **6** 条：原 4 条 + 同 kind 两实体 1 条 + CLI 1 条）

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py src/sentidb/cli.py tests/test_history.py tests/test_cli.py
git commit -m "feat(temporality): mm-history —— HISTORY OF <key> 的版本序列（摘要/墓碑/三时间轴）+ 六处清单"
```

**提交前四查**：① 全量全绿（**条数按"当时基线 + 实测净增"记**，不许照抄本文里的绝对数）；② `check_doc_references` 悬空 0；③ `git status` 白名单：4 个文件 + `M DECISIONS.md` + 计划文件；④ 没有 `MUT`、没有 import `scripts/`。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| 摘要用 `len(raw)` 当哈希 | `…digest_is_the_payload_sha256` |
| `updated_at` 缺时用入库时间顶替 | `…missing_time_axes_are_null…` |
| 墓碑状态恒 `None` | `…deleted_version_is_marked_dead` |
| 版本按 `start_row` 排而不是 `seq` | `…lists_every_version_with_seq…`（三版 seq 与行序同向时抓不到 ⇒ 夹具要让**两版的行号顺序与 seq 顺序相反**，见"实施中发现的问题"） |
| 六处漏一处（任一） | `test_cli.py` 的清单守卫 |

---


**T-i 实施订正（收口时补，与下文冲突时以本节为准）**

1. **`--as-of` 是新增参数**（下文只写"只挂 `--store`"）：spec-1 给 `FIND` 定了 `AS OF <int>`、**没给 `HISTORY` 定义** ⇒ 裁定**让两者同义**（把版本序列裁到那一刻：`seq > as_of` 不列、`dead > as_of` 记 `null`、`0 ≤ as_of ≤ head`）。**缺省 = `head` 落在 CLI**（引擎 `read_at` 保持"要求显式 `seq`"）。
2. **`s = 0` 完整判据 BLOCKED**（同 T-g）：spec §6.1 说"`s=0` ⇒ 回填快照，不是空"；新库上确实是空，迁移库上会列出 `seq=0` 基线 ⇒ 完整判据归 **spec-6**，本 Task 只断"新库 `--as-of 0` 为空"。
3. **输出形态保留"表格 + 一行 JSON"**（下文 Step 2 原文）。第二轮审查 B6 的"二选一"**不采纳**：表格给人看、JSON 给管道，受众不同。
4. **时区**：`mm-history` 的入库时间列按 spec §6.3 用 **`Asia/Shanghai`**（`+08:00`）；JSON 的 `committed_at` 是 **epoch 整数**，不受影响。
   ⚠️ **收尾必办（不在本 Task）**：`cli.py` 另 **9 处** `_fmt_time(...)`（`timestamp=`、时间直方图、检索命中、事件首末见等）仍是 UTC `Z`，与 spec §6.3「全仓唯一时区」冲突 ⇒ 须在 T-l1 之后统一收口。
   ⚠️ **应用时间**（`created_at`/`updated_at`）**按 payload 原样显示**（payload 带 `Z` 就显示 `Z`）——那是用户数据，不是库时间戳。
5. **"死没死"只有一个谓词**：`multimodel._alive_at(dead, seq)`（`dead is None or dead > seq`）；`_visible_at` 与 CLI 的 `--as-of` 都调它。**改坏一处，两个读口的用例一起红**（这是单点判据的可测量形态）。
6. **行段也有形状门**：`_check_row_segment_shape`（`len(segment) >= committed_rows[kind]`），放在**共用读 helper** 里 ⇒ `read_raw()` / `row_dead_seq()` / `HISTORY` 三处一起继承；**不修则 `.rows` 被截成 0 字节会让 `IndexError` 逃成 Traceback**（与 T-h 的墓碑形状门对称）。
7. **`history_of` 的段句柄只开一次**（`_row_segment_for_reading` + `finally`），共用 helper 拆成 `_row_bytes_of_segment()` / `_row_death_of_segment()` 两个——**不能合成一个**，因为 `read_raw()` 的契约是**绕过墓碑**，合一个会逼它碰死亡半边。
8. **TSV 与 `versions.log` 分叉**：读口**不诊断**（派生索引坏了由 `rebuild_version_index()` 负责），已在 docstring 登记。

## Task T-j: `DataDirLock` 三点接线 + 四条失效模式

**Files:** `src/sentidb/multimodel.py`（改）、`src/sentidb/storage/lockfile.py`（改：可重入计数、双句柄探针、`_pid_alive`、pid 接管）、**`src/sentidb/storage/segment_kind.py`（改：`Busy`）**、`tests/test_mm_lock.py`（新）

**依赖**：无（可与 ②③ 并行）。

**spec 裁定承接：** spec-1 §10.2（**接线三个点**：`_recover` / `_begin` / `_commit_atomically`，**有写者即拒绝**；**不承诺 `--read-only`**）、同节的**四条失效模式表**（① 两进程同时开 ⇒ 后到者 `BUSY`（退出码 2）、**不许降级只读**；② 一进程持锁 + `snapshot` ⇒ **`snapshot` 也取锁**，取不到即 `BUSY`；③ 网络盘/同步盘上 `msvcrt.locking` 失效 ⇒ 开库时**探针自检**（先锁后解、再验），失败即 `UNSUPPORTED_FORMAT` + 提示"不要放在网络盘"；④ **锁文件被删** ⇒ Windows 字节锁是**强制**的，已有句柄仍持有；但**新进程能拿到锁** ⇒ 开库时校验 `<dir>/LOCK` 的 `pid` **存活**，死则接管、活则 `BUSY`）

**今天**：`DataDirLock` 只接在 doc 库（`storage/engine.py:118`、`migrate.py:505`），**`multimodel.py` 里零锁**。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_mm_lock.py
"""多模型库的目录锁：三点接线 + 四条失效模式。

判据来源：spec-1 §10.2（含四条失效模式的期望行为表）。
"""
import subprocess
import sys
from pathlib import Path

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm


def test_a_second_store_on_the_same_dir_is_refused_with_busy(tmp_path):
    """失效模式 ①：两进程同时开 ⇒ 后到者 **`BUSY`**（退出码 2），**不许降级只读**。"""
    first = mm.MultiModelStore(tmp_path, embedding=None)
    first.create()
    try:
        with pytest.raises(mm.Busy):
            mm.MultiModelStore(tmp_path, embedding=None)
    finally:
        first.close()
    mm.MultiModelStore(tmp_path, embedding=None).close()      # 放锁之后可以开


def test_the_lock_is_taken_at_recover_begin_and_commit(tmp_path):
    """spec-1 §10.2 的**三个接线点**：`_recover` / `_begin` / `_commit_atomically`。

    红的样子：只在开库时取锁 ⇒ 两个进程可以**交替**提交，`_drop_orphan_tails` 会互截。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    assert store.lock_depth == 0
    store._begin()
    try:
        assert store.lock_depth > 0, "`_begin` 必须持锁"
    finally:
        store._rollback()
    assert store.lock_depth == 0, "回滚后放锁"
    store.close()


def test_a_dead_lock_holder_is_taken_over(tmp_path):
    """失效模式 ④：`LOCK` 里的 pid **已死** ⇒ 接管（不是永久 `BUSY`）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()
    lock = tmp_path / "LOCK"
    lock.write_text("999999\n", encoding="utf-8")        # 不存在的 pid
    again = mm.MultiModelStore(tmp_path, embedding=None)   # 不许抛
    again.close()


def test_a_live_lock_holder_makes_a_new_process_busy(tmp_path):
    """失效模式 ④ 的另一半：pid **活着** ⇒ `BUSY`（退出码 2）。

    ⚠️ 两个坑都在这里：
    ① 子进程**必须自己 `except Busy: sys.exit(2)`**——否则未捕获异常的退出码是 **1**，
       断言 `== 2` 恒假（这就是审查抓到的"恒红判据"）；
    ② `sys.path` 不能用 `r'src'`（pytest 的 cwd 未必是仓库根，`pythonpath=["src"]` **不传给子进程**）
       ⇒ 用 `Path(__file__).resolve().parents[1] / "src"`，与 `tests/test_lockfile.py:110` 同一写法。
    """
    src = Path(__file__).resolve().parents[1] / "src"
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    try:
        (tmp_path / "LOCK").write_text(f"pid={_current_pid()}\n", encoding="utf-8")   # 注意 `pid=` 前缀
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(src)!r})\n"
            "from sentidb.multimodel import MultiModelStore\n"
            "from sentidb.storage.segment_kind import Busy\n"
            "try:\n"
            f"    MultiModelStore({str(tmp_path)!r}, embedding=None)\n"
            "except Busy:\n"
            "    sys.exit(2)\n"
            "sys.exit(0)\n"
        )
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert done.returncode == 2, \
            f"子进程应退 2（BUSY），实际 {done.returncode}：{done.stderr[-400:]}"
    finally:
        store.close()


def _current_pid():
    import os
    return os.getpid()


def test_a_filesystem_without_working_locks_is_refused_by_probe(tmp_path, monkeypatch):
    """失效模式 ③：**两句柄互斥探针**失败 ⇒ `UNSUPPORTED_FORMAT` + 提示。

    ⚠️ 原写法两处都错（审查实测）：
    ① `monkeypatch.setattr(mm.DataDirLock, "_try_lock", …)` 的目标不存在——`_try_lock` 是
       **`sentidb.storage.lockfile` 的模块级函数**（`lockfile.py:140`），不是方法；`mm.DataDirLock` 也没有。
    ② 语义反了：`_try_lock → False` 的意思是"**被别人占着**"= **`Busy`**，不是"平台不支持"。
       "锁不互斥"的形态是**第二个句柄也能抢到**。
    ⇒ 要模拟的是"探针里第二个句柄**抢成功了**"。
    """
    import sentidb.storage.lockfile as lk

    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    store.close()

    real_try_lock = lk._try_lock
    calls = {"n": 0}

    def fake_try_lock(fh):
        calls["n"] += 1
        # 第一次（真锁）正常；第二次（探针句柄）**假装抢到了** ⇒ 说明锁不互斥
        return True if calls["n"] >= 2 else real_try_lock(fh)

    monkeypatch.setattr(lk, "_try_lock", fake_try_lock)
    with pytest.raises(mm.UnsupportedFormat) as caught:   # 钉具体异常，不用 ValueError（会被 Busy 混）
        mm.MultiModelStore(tmp_path, embedding=None)
    text = str(caught.value)
    assert "UNSUPPORTED_FORMAT" in text and "网络盘" in text


**Run:** `python -m pytest -q tests/test_mm_lock.py`
**Expected: FAIL（4 failed / 1 passed）**

| 用例 | 今天的实际形态（**第二轮审查逐条核过**） |
|---|---|
| `…second_store_…_busy` | `AttributeError: … no attribute 'Busy'` |
| `…lock_is_taken_at_recover_begin_and_commit` | `AttributeError: … no attribute 'lock_depth'` |
| `…dead_lock_holder_is_taken_over` | **今天通过**（没有锁 ⇒ 谁都能开）⇒ 它是**回归守卫**，不是 FAIL 项 |
| `…live_lock_holder_…_busy` | 子进程**退 0**（今天 mm 无锁，正常开库）——**不是**"退 1" |
| `…without_working_locks_…` | `AttributeError`（`mm.DataDirLock` 不存在；`_try_lock` 是**模块级函数**不是方法）——**不是** `DID NOT RAISE` |

> ⚠️ **这行的数字与形态原先是错的**（写成 5 failed / 0 passed，且把第 4 条写成"退 1"、第 5 条写成 `DID NOT RAISE`）。照错的写，执行者会以为夹具坏了。

### - [ ] **Step 2: 实现**

1. **`Busy` 与既有的 `DataDirBusy(RuntimeError)` 必须并存，不许造第二个同义类**（这是"守卫不许破"逼出来的，不是偏好）：
   - 写成 **`class Busy(DataDirBusy, ValueError)`** —— 既有 `tests/test_lockfile.py` 里 `pytest.raises(DataDirBusy)` 与 `"已被占用"` 文案**一条都不红**，同时 `Busy` 也是 `ValueError`（与 `UnsupportedFormat` / `Corrupt` 同一层）。
   - 理由：doc 库今天抛 `DataDirBusy`（`lockfile.py:45`、`engine.py:118-120`），`web.py` 也按 `RuntimeError` 分支；另立一个纯 `ValueError` 的同义类会让"有写者"这一个条件在两条路径上分叉。
   - **退出码 `2`（`BUSY`）不在本 Task** ⇒ 标 **`BLOCKED·归 spec-3 的 plan`**：`cli.py` 今天**没有任何退出码映射**（`:2961-2966` 一律 `return 1`），而 `cli.py` 也不在本 Task 的 Files 里。**不许**留半句"`cli` 把它接到 2"就算完。
2. **锁的生命周期（钉死，二选一，推荐 A）**：
   - **(A) 开库长持锁**：`acquire` 在 `__init__` 里 `path.mkdir(...)` **之后、任何读盘之前**（`_load` 在 `:739`、`_load_commit` 在 `:750`、`_recover` 在 `:751`——**只包 `_recover` 是错的，那是"先读了半截再上锁"**）；直到 `close()` 或构造失败才 `release()`。`lock_depth` **只数嵌套节段**（开库那次不计）⇒ 用例里的 `lock_depth == 0` 才成立，同时第一个 store 仍持锁、第二个 store 会 `Busy`。
   - (B) `lock_depth` 数全部进入 ⇒ 第一条断言改成 `== 1`。
3. **`_begin` / `_commit_atomically` 是嵌套节段，必须在成功路径上配对释放**：
   - `_begin` 进入 +1；**`_commit_atomically` 换完提交点即把这次的 +1 还掉**（"提交点换完 = 事务窗口结束、深度回开库基线"）；
   - `_rollback` 同样还掉；
   - ⚠️ **只在 `_rollback` 分支平衡是不够的**：自然写法会留下**永久 +1**，下一次 `_begin` 变 2、永远回不到 0，而**给定用例一条都不会红**（它们只测回滚路径）。⇒ **Step 1 必须补一条"`put` 成功后 `lock_depth == 0`"**。
4. **可重入必须"跳过内核调用"，且 pid 与重入无关**：
   - 实测：同一句柄第二次 `_try_lock` 返回 **`False`**（`msvcrt.locking` 对同句柄重复锁同一区间失败）⇒ 只 `depth += 1` 再调内核，`_begin` 会**把自己挡成 BUSY**。⇒ `depth > 0` 时 **`depth += 1; return`**（**不碰内核**）；`release` 递减，**归零才** `_unlock` + 关句柄。
   - ⚠️ **删掉"同进程按 pid 判为自己"**：实测同一进程里**第二个 `DataDirLock`（新文件对象）就该 `DataDirBusy`**（内核按**文件对象**记账），`tests/test_lockfile.py:33-37` 正是靠这条绿着。**pid 只用于"锁文件里记录的持有者是不是另一个活进程"**，与重入无关。
   - Step 1 补一条直接用例：同一实例 `acquire` ×2 / `release` ×2，**第一次 release 之后 `held` 仍为真**。
5. **失效模式 ③ 的探针必须是"两个句柄互斥"**，不是"锁→解→再锁"：
   - 同一句柄上"锁→解→再锁"**必然成功**（解了当然能再锁），它只证明"文件能打开"；网络盘/SMB 的失效形态是"**锁调用成功但不互斥**"——只有**第二个文件对象**去抢才能发现。
   - 做法：拿到真锁**之后**，用第二个 `DataDirLock` 抢同一 `_LOCK_OFFSET`；**抢到 ⇒ 立刻解开并抛 `UnsupportedFormat`**（消息含 `UNSUPPORTED_FORMAT` 与"不要放在网络盘"）；抢不到 ⇒ 正常。
   - **顺序写死**：先抢真锁（失败 ⇒ `Busy`）→ 再做互斥探针（失败 ⇒ `UnsupportedFormat`）。**不许把 ① 的 BUSY 报成 ③ 的 UNSUPPORTED_FORMAT。**
   - 探针**只在该路径真的 acquire 时执行**（`StorageEngine` 有 `lock=False` 的用法，`scripts/measure_*.py` 靠它打开真库）⇒ 别塞进 `DataDirLock.__init__`。
6. **失效模式 ④ 的可实现语义（原写法在 Windows 上不可达）**：
   - 实测：持有期间 `LOCK.unlink()` ⇒ **`PermissionError [WinError 32]`**（Windows 上锁文件删不掉）⇒ spec ③ 那句"锁文件被删"**只在 POSIX 成立**，计划里要注明。
   - 可实现语义：**取锁成功之后**校验 pid —— 若是**另一个活进程**（且不是我自己的句柄）⇒ 释放并 `Busy`；是**死 pid** ⇒ 接管（重写 pid）。
   - `_pid_alive(pid)` 单写一个助手：**Windows 不能 `os.kill(pid, 0)`**（实测：`signal.CTRL_C_EVENT == 0` ⇒ 它会向**共享控制台**发 Ctrl-C，把调用方自己打断；不存在的 pid 抛的是 `OSError(22, …, WinError 87)` 而**不是** `ProcessLookupError`）⇒ Windows 走 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE)` + `GetExitCodeProcess`（`87` ⇒ 死，`5` 拒绝访问 ⇒ 活）；POSIX 才用 `os.kill(pid, 0)` + `ProcessLookupError`。
   - **登记已知边界：PID 复用**——死者的号被无关活进程复用会让目录永久 `BUSY`；报错里给出 pid 与"确认后删 `LOCK`"的指引。
7. **失效模式 ②（`snapshot` 也取锁）：本轮记为"不可判"，不算漏做。**
   - `snapshot` 若做成**实例方法**，②（"一进程持锁 + 另一进程 snapshot"）**根本测不出来**——另一个进程要先构造 store，而构造就 `Busy`。
   - ⇒ 本 Task **不写 ② 的用例**；`T-k` 的变异表里"`snapshot` 不取锁"那一行必须标成 **`预期存活（② 本轮不可判）`**，**不许**锚到一条不存在的用例上（charter §9-2）。
   - 若后续裁定 `snapshot` 做成**模块级入口**（自己取锁、不依赖已开 store），则 ② 立刻可判：加一条"一进程持锁 ⇒ 另一进程 `snapshot` 报 `Busy`"的用例，并把那条变异接上去。**这一步等裁定，不自行改**。

**构造失败与关闭都要释放（照 doc 库的成例）**：
- `__init__` 整体 `try/except BaseException → release() → raise`（doc 库有 `engine.py:174-176` 的 `_release_after_failed_open` 与 `test_lockfile.py:47-61` 的回归用例，mm 一个都没有）；
- `close()` 释放且**幂等**；补一条"构造失败后能重开"的 mm 用例。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）（**前提**：T-i 已落；若顺序调整，按当时的基线加）

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py src/sentidb/storage/lockfile.py src/sentidb/storage/segment_kind.py tests/test_mm_lock.py
git commit -m "feat(temporality): DataDirLock 三点接线（recover/begin/commit）+ 四条失效模式（BUSY/探针/pid 接管）"
```

**提交前四查**：① 全量全绿；② `check_doc_references` 悬空 0；③ `git status` 白名单：本 Task **4** 个文件（`multimodel.py` / `lockfile.py` / `segment_kind.py` / `test_mm_lock.py`）+ `M DECISIONS.md` + 计划文件；④ **`tests/test_lockfile.py` 既有的 doc 库锁用例一条不许红**（`Busy` 继承 `DataDirBusy` 就是为了这个）。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| 只在开库时取锁（不接 `_begin`/`_commit`） | `…lock_is_taken_at_recover_begin_and_commit` |
| 取不到锁时降级只读 | `…second_store_…_busy` |
| pid 判定恒"活着" | `…dead_lock_holder_is_taken_over` |
| pid 判定恒"死了" | `…live_lock_holder_…_busy`（子进程退 2 那条） |
| 跳过探针自检 | `…without_working_locks_…` |

---

## Task T-k: `snapshot` —— 只 link 已封存段 + `recover="report"`

**Files:** `src/sentidb/multimodel.py`（改：`recover=` 形参 + `snapshot()`）、`tests/test_snapshot.py`（新）

**依赖**：**T-j**（`snapshot` 也取锁，§10.2 ②）+ **T-e**（`mark_rebuilt()` —— 用例要靠它区分"冻结"与"碰巧相同"）+ **T-a**（`head` 读数）。

**spec 裁定承接：** spec-1 §8.1 四条裁定（① **只对已封存段 `os.link`，未封存段 copy**；② **最后拷 `commit.json`**；③ 快照以 **no-truncate 模式**打开（`_recover` 只报告、不截断）；④ 快照同时**冻结 `source_commit_seq` 与 `corpus_lineage`**）、§12-4（**判据必须查时序**：**活库再提交 N 次，快照的字节数与读数不变**）、spec-1 §13（`MultiModelStore(path, recover="truncate"|"report")` —— **今天不存在，要造**，`DECISIONS` D-11）

**为什么不能无脑 `os.link` 全部**：段永远可追加（SEEK_END）⇒ 快照与活库**共享 inode** ⇒ 打开快照时 `_recover` 会按旧长度 `os.truncate`，**截的是活库的字节**。锁按目录，挡不住。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_snapshot.py
"""`snapshot`：只 link 已封存段、未封存段 copy、no-truncate 打开、时序判据。

判据来源：spec-1 §8.1 / §12-4；D-11（`recover=` 形参要造）。
"""
import hashlib
import json

import pytest

from sentidb.identity import EntityKey
import sentidb.multimodel as mm


def put_q(store, src_id, title, vec):
    store.put(EntityKey("question", src_id),
              row={"src_id": src_id, "title": title}, vector=vec)


def test_the_snapshot_does_not_change_when_the_live_library_keeps_committing(tmp_path):
    """**§12-4 的时序判据**：活库再提交 N 次，快照的**字节数与读数不变**。

    只查状态抓不到这个 bug——它只在"活库继续写、快照同时被打开"这个**时序**上现形。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.snapshot(snap)
    # ⚠️ **不能用 `st_size` 比**：B+ 树一页装 31 个键，1 行 → 5 行仍在同一页 ⇒
    #    若实现把 `idx-*.btree` 也 link 了，"长度不变"照样成立，而快照内容已经跟着活库变了。
    #    用内容哈希；并且**额外断言"快照里不许有与活库共享 inode 的可变文件"**。
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in snap.iterdir()}
    before_rows = json.loads((snap / "commit.json").read_text(encoding="utf-8"))

    for i in range(2, 6):                                # 活库再提交 4 次
        put_q(store, 9000 + i, f"v{i}", [0.1 * i, 0.2, 0.3, 0.4])
    store.close()

    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in snap.iterdir()}
    assert after == before, "活库写完之后，快照的内容必须一字不变"
    # 只有**封存**的 `.edges` 允许共享 inode；其余共享就是"快照会跟着活库变"的现场
    for p in snap.iterdir():
        live_twin = live / p.name
        if live_twin.exists() and not p.name.endswith(".edges"):
            assert p.stat().st_ino != live_twin.stat().st_ino, \
                f"{p.name} 与活库共享 inode，但它是可变文件"
    assert json.loads((snap / "commit.json").read_text(encoding="utf-8")) == before_rows

    opened = mm.MultiModelStore(snap, embedding=None, recover="report")
    try:
        # ⚠️ **不许用 `opened.all_keys()`**：T-g 的 Step 2 明写 `all_keys` 只活在 `read_at` 视图上、
        #    **不许在 `MultiModelStore` 上新增这个公开口**（全仓 0 命中）。用已有的 `all_rows`。
        assert len(opened.all_rows("question")) == 1, "快照应当只有那 1 行"
    finally:
        opened.close()


def test_the_snapshot_freezes_source_commit_seq(tmp_path):
    """**"冻结"要能区分"碰巧相同"**：快照后把活库推进（`mark_rebuilt()`），快照里必须**仍是 0**。

    ⚠️ 原计划断 `== 1` 是**错的**：spec-1 §13 明写"建库写 0、**不做逐提交更新**"，而夹具
    只 `create()` + 一笔 `put`（没有全库重建）⇒ 正确答案是 **0**。那条断言会打红 T-e 的
    `test_source_commit_seq_starts_at_zero_and_is_not_bumped_per_commit`，逼实现向判据让步。
    """
    live = tmp_path / "live"
    snap = tmp_path / "snap"
    store = mm.MultiModelStore(live, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.snapshot(snap)
    store.mark_rebuilt()                       # 活库的 source_commit_seq 变成 head=1
    store.close()

    live_cp = json.loads((live / "commit.json").read_text(encoding="utf-8"))
    snap_cp = json.loads((snap / "commit.json").read_text(encoding="utf-8"))
    assert live_cp["source_commit_seq"] == 1, "活库重建后应当写到 head"
    assert snap_cp["source_commit_seq"] == 0, "**快照必须冻结在拷走那一刻**"


def test_report_mode_reports_but_does_not_truncate(tmp_path):
    """D-11：`recover="report"` ⇒ `_recover` **只写读数、跳过 `os.truncate`**。

    红的样子：`report` 模式仍然截断 ⇒ 快照/活库的字节被改，§12-4 直接失效。
    """
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    # 手工在某个被 tracked 的文件尾巴上加字节（模拟"崩在提交之前的孤儿"）
    target = tmp_path / "question.rows"
    original = target.stat().st_size
    with open(target, "ab") as handle:
        handle.write(b"\x00" * 7)

    opened = mm.MultiModelStore(tmp_path, embedding=None, recover="report")
    try:
        assert opened.recovered_tails, "必须报出来"
        assert target.stat().st_size == original + 7, "**不许**截断"
    finally:
        opened.close()


def test_default_mode_still_truncates(tmp_path):
    """缺省仍是 `recover="truncate"`（**不许**把缺省也改成 report）。"""
    store = mm.MultiModelStore(tmp_path, embedding=None)
    store.create()
    put_q(store, 9001, "v1", [0.1, 0.2, 0.3, 0.4])
    store.close()

    target = tmp_path / "question.rows"
    original = target.stat().st_size
    with open(target, "ab") as handle:
        handle.write(b"\x00" * 7)
    opened = mm.MultiModelStore(tmp_path, embedding=None)
    try:
        assert target.stat().st_size == original
    finally:
        opened.close()
```

**Run:** `python -m pytest -q tests/test_snapshot.py`
**Expected: FAIL（3 failed / 1 passed）**

| 用例 | 今天的形态 |
|---|---|
| `…does_not_change_when_the_live_library_keeps_committing` | `AttributeError: … no attribute 'snapshot'` |
| `…freezes_source_commit_seq` | 同上（外加它现在还要 `mark_rebuilt`，属 T-e） |
| `…report_mode_reports_but_does_not_truncate` | `TypeError: __init__() got an unexpected keyword argument 'recover'` |
| `…default_mode_still_truncates` | **今天通过**（`_recover` 现在就在按 `lengths` 截断）⇒ 它是**回归守卫**（charter §9-2），不是 FAIL 项 |

> ⚠️ 原写"4 failed / 0 passed"是错的：第 4 条今天就是绿的。**别把它也算成该红了**，否则执行者会以为夹具坏了。

### - [ ] **Step 2: 实现**

1. **形参**：`__init__(..., recover: str = "truncate")`；只接受 `"truncate"` / `"report"`，其它 ⇒ `ValueError`。
2. **`_recover` 分两种**：`"truncate"` 照旧；`"report"` 只写 `recovered_short` / `recovered_tails` **并跳过 `os.truncate`**（spec-1 §13 的原文）。
   ⚠️ **光跳过 `_recover` 不够**：`_begin()` 里的 `_drop_orphan_tails()`（`:1990-2007`）**照样无条件截断**。
   ⇒ 必须**三选一**并写死（推荐 ①+③）：① `report` 模式下 `_begin()` **直接抛 `ValueError`（禁写）**；② `_drop_orphan_tails` 也看模式；③ `snapshot()` 在快照目录里落一个 `SNAPSHOT.json`（`{"opens_with": "report"}`），`__init__` 见到它就**强制 report 并禁写**——这样"调用方忘了传 `recover="report"`"不再是致命的。
3. **`snapshot(target)`**：
   - **目标目录必须不存在或为空**（否则新旧文件混成一个打不开的库）；`commit.json` 用 `.tmp` + `os.replace` 落，拷完 `fsync`；
   - **先取锁**（`DataDirLock`，见 T-j 的裁定），取不到 ⇒ `Busy`；
   - **`os.link` 只对 `.edges` 且 `GraphSegment.sealed` 为真**：
     ⚠️ **"已封存段"在本库里只有这一种**——`RowSegment` / `VectorSegment` **没有 `sealed`**（一个 kind 一个文件、`append` 里 `SEEK_END`，**永远可追加**）；`class Segment` 在全树**不存在**。照"行段/边段都有 `sealed`"写只会二选一：`AttributeError`，或"全当未封存 ⇒ 全部 `copy2`"——后者让裁定① 变 no-op 而**没人发现**。
     ⇒ 白名单：**`schema.json` + 全部 tracked 名字（`_tracked_names()`）+ 每个 sealed 图的 `.out`/`.in`**，`commit.json` **最后**；其余（`*.rows` / `vectors.seg` / `vectors.ids` / `nodes.map` / 两族 `.del`）**一律 `copy2`**。
     ⚠️ 漏 `schema.json` ⇒ 开快照当场 `FileNotFoundError: 不是多模型库`（红在错的地方）；漏 `.out/.in` ⇒ `graph_gaps` 报"封存过却缺 CSR"。
   - **索引 `idx-*.btree` 显式不拷**：读路径本来就允许没有索引（`_index_if_present`），答案不变；用例里断言"快照打开后 `verify()` 的索引缺口是预期内的"。
   - **`source_commit_seq` 的"冻结"是拷 `commit.json` 的自然结果**，不是一次动作；`corpus_lineage` **本轮不做**（`src/` 0 命中）⇒ 那一格标 **`BLOCKED·归 spec-6 的 plan`**，**不许**写成"跳过并记一条"这种没有落点的动作。
4. 快照**以 `recover="report"` 打开**——`snapshot()` 的 docstring 要写死这句话，且（按第 2 条的 ③）落 `SNAPSHOT.json` 让它变成机械约束而不是口头约定。

### - [ ] **Step 3: 跑测试**

```
python -m pytest -q
```

**Expected:** **全量全绿**——记「跑之前那次的 passed 数 **+ 本 Task 实测净增**」（**绝对条数作废**：旧稿那个算式是估计值）

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/multimodel.py tests/test_snapshot.py
git commit -m "feat(temporality): snapshot（只 link 已封存段、未封存 copy、no-truncate 打开）+ recover=report 形参"
```

**提交前四查**：① 全量全绿（基线 + 实测净增）；② `check_doc_references` 悬空 0；③ `git status` 白名单：2 个文件 + `M DECISIONS.md` + 计划文件；④ 既有 `_recover` 相关用例一条不红。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| 全部 `os.link`（含未封存段） | `…does_not_change_when_the_live_library_keeps_committing` |
| 先拷 `commit.json` 再拷段 | 同上（读数会看到"提交点指向不存在的字节"） |
| `report` 模式仍截断 | `…report_mode_reports_but_does_not_truncate` |
| 缺省改成 `report` | `…default_mode_still_truncates` |
| `snapshot` 不取锁 | **`预期存活`** —— ② 本轮**不可判**（`snapshot` 是实例方法时，另一个进程先构造就 `Busy`）。**不许**锚到一条不存在的用例上（charter §9-2） |

---

## Task T-l: 19 棵 B+ 树的前缀压缩 + 填充率（**不建 run、不引 `INDEX_WRITERS`**）

**Files:** `src/sentidb/index/btree_file.py`（改）、`tests/test_btree_file.py`（改/加）。⚠️ **`scripts/measure_index_rebuild.py` 不在 Files 里**——它实测只输出毫秒、还要求 v2 库的 `segments/manifest.json`，量不了本 Task 要的 B/条与 MiB。

**依赖**：**与所有改 `multimodel.py` 的 Task 串行**（若裁定把 `INDEX_ORDER` 划进本 Task，就会触及 `multimodel.py` 的 `INDEX_ORDER` / `max_key_bytes` / `_PAGE_HEADER_BYTES` 与 `tests/test_relational_engine.py:337-356` 的推导）⇒ **建议把本 Task 排在最后**。纯 `btree_file.py` 的那部分（前缀压缩 + 重建确定化 + `MAGIC`）**无前置依赖**。

**spec 裁定承接：** spec-1 §9「现有 19 棵 B+ 树保留，但必须**加前缀压缩 + 填充率控制**」+ §9 的判据表（**本轮只落两条**：压缩后 `user.src_id` 单条 **≤ 60 B**、19 棵合计 **≤ 40 MiB**；**索引重建可复现**——同一行段两次重建字节相同）、`DECISIONS` **D-06**（**本轮不建 run、不引入 `INDEX_WRITERS` 常量**；"点查 ≤10 µs"**本轮不落地**——没有 run 就没有载体，空集判据恒真）

> ⚠️ **本节是 T-l1 撰写时的计划原文，保留作历史记录。** T-l2 已落地（D-41：`order` 32→255、
> 按字节装满、`MAX_INDEX_KEY` 解耦；实际做法见下面 Step 2 的 **2'**）。本节里凡是写
> **`BLOCKED`** / **"`≤60` 不可达"** / 只报 **190.6** 的段落都是**当时**的结论，
> **验收口径以「完成标准 #8」与 D-41 为准**（两条路径分开报：重建 47.1 / 增量 64.5）。

**今天的读数（实测，2026-10-25，`build/mm_real_v3/mm`）**：

| 项 | 今天（实测） | 目标 |
|---|---|---|
| `idx-user-src_id.btree` | **24,076,320 B ÷ 126,308 = 190.6 B/条** | **≤ 60 B/条** —— `BLOCKED`（见下） |
| 19 棵合计 | **118,403,680 B = 112.92 MiB** | **≤ 40 MiB** —— 同样 `BLOCKED`，理由同上 |

> ⚠️ **两个数订正过**：合计原写 `118,383,680`（**少 20,000 B**），实测逐棵相加是 **118,403,680**。
> 另外 spec §9 那句"键 32 B ⇒ 6.0×"**是笔误**：真实键是 **78 B**（`["user","<32hex>","<32hex>"]`——同一个 `src_id` 写了两遍），`190.6/32 ≈ 5.96` 被当成了键长。**键越短的树 B/条反而越高** ⇒ 主导项是 `order` 的每页条数上限，不是键长。
>
> **`≤60 B/条` 为什么 BLOCKED**：一页最多 `order = 32` 条、`PAGE_SIZE = 4096` ⇒ **128 B/条 是地板**（已实测）。要 ≤60 必须 `order ≥ 69`，而 `INDEX_ORDER` 在 **`multimodel.py`**、**不在本 Task 的 Files 里**。⇒ 这一格**等「待主控定」#1**：要么改 spec §9 的目标，要么把 `multimodel.py` 划进 Files。**本 Task 的 Step 1 因此没有"实现前能红"的判据**，这是如实记录，不是漏写。

### - [ ] **Step 1: 先写失败测试**

```python
# tests/test_btree_file.py（追加）
"""前缀压缩与填充率。

判据来源：spec-1 §9 的判据表（本轮只落两条，D-06）。

⚠️ **`≤60 B/条` 在 `order=32` 上数学不可达**（**2026-10-25 实测**：`PAGE_SIZE = 4096`
÷ `order = 32` = **128 B/条 是地板**，与键长无关）⇒ 那一格挂
**`BLOCKED：要先定 order 提不提`**（见「待主控定」#1）。
**本文件落的是能落的两件**：① 把"不可达"这件事本身钉成判据（而不是写一个恒真的外推）；
② 重建可复现。
"""
import os
from pathlib import Path

from sentidb.index.btree_file import PAGE_SIZE, BTreeFile

#: 实测口径（2026-10-25，`build/mm_real_v3/mm`）：分母是 `user.rows` 的**记录数** 126,308，
#: **不是** `commit.json.nodes_next`（101,990，那是图节点数；用它算得 236.07 B/条）。
REAL_USERS = 126308
REAL_USER_SRC_ID_BYTES = 24076320     # = 24,076,320 / 126,308 = 190.6 B/条


def real_btree_stats(root):
    """真库 19 棵的实测：`(文件数, 总字节, 总条目)`。**只读**。

    ⚠️ **`order` 必须从文件头解**（`[8:12]` 的 u32），**不许**用 `BTreeFile(p)` 的默认
    `order=64`：盘上那 19 棵是 `order=32`（T-l2 之后是 255），用另一个 order 打开会抛
    `UnsupportedFormat`（"B+ 树的形状依赖 order"）——**测量命令自己先崩**，看到的不是读数。
    ⚠️ 条目数若 `stats()` 里没有 `entries` 键，用该 API 实际提供的那个（执行时以真实
    签名为准，**不许**自己解析页格式——那是第二份解析器）。
    """
    import struct
    from sentidb.index.btree_file import BTreeFile

    def order_of(path):
        with open(path, "rb") as fh:
            header = fh.read(12)
        return struct.unpack_from("<I", header, 8)[0]      # MAGIC 8 B 之后是 order

    paths = sorted(Path(root).glob("idx-*.btree"))
    total = sum(p.stat().st_size for p in paths)
    entries = sum(BTreeFile(p, order=order_of(p)).stats()["entries"] for p in paths)
    return len(paths), total, entries


def test_sixty_bytes_per_entry_is_unreachable_at_order_32():
    """**把"不可达"钉成判据**，而不是写一个不看实现的恒真外推。

    一页最多 `order` 条 ⇒ 每条 ≥ `PAGE_SIZE / order`。order=32 ⇒ **128 B 是地板**；
    要 ≤60 必须 `order ≥ 69`（`-(-4096 // 60)`）。所以 spec §9 那条目标**必须先提 order**。
    """
    assert PAGE_SIZE == 4096
    assert PAGE_SIZE // 32 == 128, "order=32 的每条下限"
    assert -(-PAGE_SIZE // 60) >= 69, "要 ≤60 B/条，order 至少 69"
    # 今天实测 190.6 B/条（算式写出来，不抄结论）
    assert round(REAL_USER_SRC_ID_BYTES / REAL_USERS, 1) == 190.6


def test_a_rebuild_from_the_same_row_segment_is_byte_identical(tmp_path):
    """spec-1 §9：**索引重建可复现**（同一行段两次重建，字节相同）。

    ⚠️ **这条今天大概是绿的**（`_fill_index` 按 row_id 升序 put、路径上没有 dict/set 参与）
    ⇒ 按 charter §9-2 它算**回归守卫**，不是"实现前该红"的那一类。执行时先跑一次确认，
    若已绿就如实标注。
    """
    from sentidb.multimodel import MultiModelStore
    from sentidb.identity import EntityKey

    store = MultiModelStore(tmp_path, embedding=None)
    store.create()
    for i in range(20):
        store.put(EntityKey("question", 9000 + i),
                  row={"src_id": 9000 + i, "title": f"t{i}"},
                  vector=[0.1, 0.2, 0.3, 0.4])
    path = tmp_path / "idx-question-src_id.btree"
    store.rebuild_indexes()                    # 第一次
    first = path.read_bytes()
    store.rebuild_indexes()                    # 第二次
    second = path.read_bytes()
    store.close()
    assert first == second, "同一行段两次重建必须逐字节相同"
```

**Run:** `python -m pytest -q tests/test_btree_file.py`

**Expected:** 第一条 **今天就是绿的**（它算的是常量关系，不碰实现——请如实标注为"**规则守卫**：它防的是有人把 `order` 改回去却不改目标"）；第二条**同样大概已绿**。⇒ **本 Task 的 Step 1 没有"实现前能红"的判据**，因为真正的验收判据（≤60 B/条）**被 BLOCKED 卡住**。

> ⚠️ 这一格我先前写的是"`entry_bytes` 会落在 ~36–40 B"，**那是错的**：任何 `order ≤ 64` 的树每页条目 ≤ order ⇒ `B/条 ≥ 4096/order`。若真读到 36–40 B，那条用例**今天就是绿的**。
> **执行者请先把真库读数跑出来（`real_btree_stats`）再谈实现**——没有那个数，`≤60` 谈不了。

### - [x] **Step 2: 实现**（T-l2 已落，实际做法见下面 2'）

1. **页内前缀压缩（**只压叶子**）**：叶子的键改成 `(共享前缀长度, 后缀)`，前缀长度用 u8；**内部结点的分隔键必须整键存放、不参与任何前缀压缩**（它是 `bisect_right` 的导航边界）；**读侧遇到内部页里的压缩条目当场报 `Corrupt`**（不猜混格式）。**与 `_sort_key` 的输出无关**（那只决定键的**内容**，不决定**编码**）。（T-l1 / D-39 已落。）
2. **填充率控制**：分裂时目标填充率 ≥ 70%（今天的分裂点若固定 50%，9 棵树就会多一层）。

**2'（T-l2 实际做法，替代上面那条的"≥70%"口径）**：目标不是"分裂时留 70%"，而是**按字节装满**，因为一页的容量是字节、不是条数：

* **装满判据换成字节**：`_page_blob(page)` 的长度 > `PAGE_SIZE` 就分裂；`order` 退化成**条数上限**（`INDEX_ORDER` 32 → 255，为的是"键最短的那棵树按字节能装 157 条"时条数不先到顶）。⇒ **`order` 与"一页能装多长的键"解耦**：`MAX_INDEX_KEY` 保持 115，成为**业务契约**而不是页容量派生（D-41）。
* **右倾分裂**：字节满、且新键落在页的最右端 ⇒ 左页吃到 95% 的字节预算就**封存**；否则按字节均衡（并列取小 k ⇒ 均匀键仍在 `len // 2`，小 order 的既有形状不变）。顺序装载的实测填充率 **0.943**（改前 6 棵这种树是 0.50–0.53）。
* **重建路径按 key 有序装载**：`_fill_index` 先 `pairs.sort()`（键升序、同键按 row_id 升序）再 put。这不只是"确定性"——`≤60 B/条` 只有在这条路上才够：随机插入的均衡填充率上限就是 ~0.693。
* **两条路径分开记账**（不许把最好的情况当常态）：重建路径 **47.1 B/条 / 23.89 MiB**；增量随机插入路径 **64.5 B/条 / 33.06 MiB**。⇒ `≤40 MiB` 两条都达成；`≤60 B/条` **重建达成、增量未达成（差 4.5 B = 7.5%）**。全部读数与代价（分裂次数 28,567 → 6,061、装载耗时 119.6 s → 175.2 s）在 D-41。
3. **重建路径确定化**：不允许依赖 `dict`/`set` 的迭代序（那会随 `PYTHONHASHSEED` 变）——重建两次字节相同是判据。（`pairs.sort()` 对 `(索引键, row_id)` 做全序：不是哈希序。）
4. **不许**引入 `INDEX_WRITERS`、**不许**新建 run（D-06）。

### - [ ] **Step 3: 跑测试 + 真库测量（**测量内联，不用那个脚本**）**

```
python -m pytest -q
python -c "import sys,glob,os,struct; sys.path.insert(0,'src'); from sentidb.index.btree_file import BTreeFile; order=lambda p: struct.unpack_from('<I',open(p,'rb').read(12),8)[0]; ps=sorted(glob.glob('build/mm_real_v3/mm/idx-*.btree')); tot=sum(os.path.getsize(p) for p in ps); ent=sum(BTreeFile(p,order=order(p)).stats()['entries'] for p in ps); print(len(ps),'trees', tot,'B', round(tot/1048576,2),'MiB', ent,'entries', round(tot/ent,1),'B/entry')"
```

**Expected:** 全量全绿（基线 + 实测净增，**现跑现记**）；真库读数**按两条路径分开报**（D-41，2026-10-30 实测，同一批 19 棵 / 580,385 条）：**重建路径** 25,047,648 B = **23.89 MiB**、`user.src_id` **47.1 B/条**（`≤60` **达成**）；**增量随机插入路径** 34,669,152 B = **33.06 MiB**、`user.src_id` **64.5 B/条**（`≤60` **未达成**，差 7.5%）。⚠️ **不许**把重建那条当常态，也**不许**只报一个数。T-l1 之前的 190.6 B/条 / 112.92 MiB 是**改前基线**，不再作为验收读数。

> ⚠️ **不许用 `scripts/measure_index_rebuild.py`**（第二轮审查实测）：它只有 `--data-dir`、**要求 `segments/manifest.json`（v2 库）**，而 mm 库没有 ⇒ 位置参数报 `unrecognized arguments`、`--data-dir` 报"不是 v2 库"；而且它量的是**毫秒**，输出里**没有任何 B/条、MiB、条目数**，19 棵 `.btree` 它根本不碰。
> ⚠️ **旧索引文件必须先处置**：盘上实测 **163 个** `idx-*.btree` 还是 `SDBTREE1`（10 个 `build/` 库；`data/mm_demo` 的 19 个已重建为 v2）。若本 Task 改了页格式，**不升 `MAGIC` 就会把旧文件读成垃圾**。二选一并写死：① `MAGIC` 升 `SDBTREE2`，旧格式明确报错并要求 `rebuild_indexes()`；② 保留只读兼容。**测量前先对 `build/mm_real_v3/mm` 重建一次索引**，否则量的是旧文件。

### - [ ] **Step 4: 提交**

```bash
git add src/sentidb/index/btree_file.py tests/test_btree_file.py
git commit -m "perf(index): 19 棵 B+ 树加前缀压缩与填充率控制（user.src_id 190.6 → ≤60 B/条）"
```

**提交前四查**：① 全量全绿；② `check_doc_references` 悬空 0；③ `git status` 白名单：2 个文件 + `M DECISIONS.md` + 计划文件；④ `tests/test_btree_file.py` 既有的页格式用例：**凡是断言"定长键"的都要改成"压缩后仍能逐键读回"**，并**逐个说明**——这是本 Task 唯一允许改的既有断言面。

### - [ ] **Step 5: 变异测量（提交后）**

| 变异 | 该被哪条用例杀 |
|---|---|
| 不做前缀压缩（退回定长） | **`预期存活`** —— `≤60 B/条` 已 `BLOCKED`（`order` 未定），**本轮没有实现可测** ⇒ 这条变异**不许**写到验收单上 |
| 填充率仍 50% | **`预期存活`** —— 同上；而且实测叶占用本来就是 **70.3%**（22.49/32），"填充率"这条本身不产生字节收益 |
| 重建依赖 `dict` 迭代序 | `test_a_rebuild_from_the_same_row_segment_is_byte_identical`（换 `PYTHONHASHSEED` 跑两次即可现形）。⚠️ 它今天**大概已绿** ⇒ 按 charter §9-2 记作**回归守卫** |

### T-l1 实施记录（2026-10-30，按 U1 只做 T-l1）

**落地内容**

1. **键编码去重（缩键）**：`(kind, 值的保序形式, src_id)` 编成 `[u16 段数]` + 每段
   `[u16 长度][UTF-8]`，**与上一段完全相同的段**只留一个 `u16 0xFFFF` 标记。真库
   `user.src_id` 的键 **78 B → 44 B**（`src_id` 只存一次；U1 的"约 45 B"）。
2. **页内前缀压缩，只压叶子**：叶子第 2 个键起 `[u16 后缀长][u8 共享前缀长][后缀]`，
   前缀基 = 同页上一个键；**内部结点的分隔键按整键存**（读侧见到"内部页里的压缩条目"
   当场报错，不按混格式猜）。单个键条目**永远不超过** `2 + 整键字节数` ⇒
   `max_key_bytes()` 仍是够用的上界，`multimodel.py` 一行未改、`INDEX_ORDER` 未动。
3. **`MAGIC` 升 `SDBTREE2`**，旧 `SDBTREE1` ⇒ `UnsupportedFormat`（消息给
   `rebuild_indexes()`），**失败路径零字节改动**；无 v1 只读兼容（不留第二份解码器）。
   登记 **D-39**。
4. **重建确定化**：两次 `rebuild_indexes()` 逐字节相同；另起两个 `PYTHONHASHSEED`
   不同的子进程各建一份，逐文件 sha256 相同。

**真实库读数（`build/mm_real_v3/mm`，19 棵，条目 580,385 不变）**

| 项 | 今天（v1） | 改后（v2） |
|---|---|---|
| 19 棵文件合计 | 118,403,680 B = **112.92 MiB** | **118,403,680 B = 112.92 MiB（不变）** |
| 条目 | 580,385 | 580,385（逐棵相等） |
| **键载荷 / 条**（叶子键区字节 ÷ 条目） | **58.7 B**（总 34,044,786 B） | **30.6 B**（总 17,740,726 B，**−47.9%**） |
| `user.src_id` 键载荷 / 条 | **80.0 B**（键 78 B + u16） | **34.0 B** |
| `user.src_id` 每条平均（整文件） | **190.6 B** | **190.6 B（不变）** |

⚠️ **文件字节不变不是没生效，是 order 主导**：`order = 32` ⇒ 一页最多 32 条 ⇒
`4096/32 = 128 B/条` 是地板，页数只由 order 与分裂点决定（缩键改的是载荷，不是页数）。
`≤60 B/条` / `≤40 MiB` 要等 T-l2 提 `order`（本轮 `BLOCKED`），那时"页装得下"正靠这次缩键。

⚠️ **计划 Step 3 的前提不成立**：`build/mm_real_v3/mm` 的 `commit.json` 是
`format_version: 1`，而 T-e 的版本门（D-34/D-35）**今天直接拒开**（`UnsupportedFormat`）
⇒ **无法**用 `MultiModelStore.rebuild_indexes()` 就地重建。改后读数是对**同一批 19 棵树**
做的 v1→v2 转写：用 `git show 982992c:src/sentidb/index/btree_file.py` 的 v1 模块读、
按**原插入序**（`row_id` 升序，即 `rebuild_indexes` 的写入序）用新模块写；逐棵断言
`entries / leaves / height` 相等，并用**读口** `range(min_key, None)` 全量逐条比回。
另用 `data/mm_demo`（唯一能开的 v2 库）走了一次真实 `rebuild_indexes()`：15 棵（v1）→
19 棵（v2，多出的 4 棵是没有值的列），条目 39 不变，五个读口都读得回。

**未做 / 差异**

* **填充率控制（Step 2 第 2 条）未做**：U1 的 T-l1 清单里没有它，且它改的是**分裂点**
  （占用率/行为），不是页格式。做了才能让**文件字节**降下来——今天文件字节不变的
  根因之一。**留待裁定，不自取**。
* 计划测试里的 `BTreeFile(p)` 用默认 `order=64` 读真库（order=32）**必崩**、
  `REAL_USERS` 一类常量与 `190.6` 的硬断言也不适合当验收判据 ⇒ 落地时改为
  从文件头解 order、关系式用 `INDEX_ORDER` 现算、缺库 `skip`。
* 既有页格式用例改了两处（Step 4 ④ 允许的唯一断言面）：① 坏页用例里"65 = 32+17+2+JSON 键长"
  改为"**64** = 32 + 页头 + 键条目"（键条目长度用模块编码器现算；32/33/45/49 四个坏页偏移
  一位没动）；② 页溢出用例的夹具从"共享 200 B 前缀的键"改成"序号在前、前缀互不相同"——
  原夹具在 v2 下被前缀压缩压到**装得下**，于是 `pytest.raises(... "溢出")` 收不到异常、
  **那条用例直接红**（不是"空转变绿"）。
* 测试净增 **20** 条（`tests/test_btree_file.py` 31 → 51）；全量 **2409 → 2429 passed**。

### T-l1 复审收口（2026-10-30，第二笔）

复审实测又抓到两类"坏数据 ⇒ 内部异常/挂死"，以及守卫无判据的缺口。本轮全部收口：

1. **自环页指针不再挂死**：`_descend` / `_leaf_for` / `_leftmost_leaf` / `_leaf_chain` /
   `stats` 的遍历都带 `visited` 集合，重复访问页 ⇒ `Corrupt`（消息指明"成环"）。
   **实测**：去掉 `_descend` 的那道守卫，`get()` 在 20 秒限时探针里**不返回**（挂死）；
   加回去就秒报。判据 `test_a_page_pointer_cycle_is_refused_instead_of_hanging`
   （内部页孩子指回根 + 叶子 `next_page` 指回自己）。
2. **页内读取有边界门**：新增 `_need(pid, pos, need)`，逐键计数 + 值、孩子页号在
   `struct.unpack_from` **之前**先算总长度；`_read_page` 入口校验 `1 <= pid <= npages`。
   **实测**：把 `_need` 的门限放大 ⇒ 复现 `struct.error: unpack_from requires a buffer...`；
   把页号门去掉 ⇒ 复现 `OSError: [Errno 22]`。两条都变成 `Corrupt` 人话。
   判据 `test_corrupt_pages_are_reported_in_words_not_as_a_struct_error`（三条：值区越界 /
   孩子页号 0 / 孩子页号 > npages）。
3. **雷 2 的读侧守卫长牙了**：把"内部页出现压缩条目"的检查改成 `if False` 曾让全部用例
   全绿 ⇒ 补 `test_an_internal_page_with_a_compressed_entry_is_refused`（手工把内部页
   第 2 个键写成压缩条目 ⇒ `Corrupt`，消息含"内部结点"）；去掉守卫实测红。
4. **压缩模式无默认值**：`_encode_keys` / `_decode_keys` 的 `compress` 改为**必填**
   （D-39 的"不猜混格式"）。判据 `test_the_compression_mode_has_no_optimistic_default`。
5. **叶子首键必须是整键**：叶子第 1 条被写成"前缀 0 + 全长后缀"虽然解码仍对，但那是混格式
   ⇒ `Corrupt`。判据 `test_a_leaf_first_entry_must_be_a_whole_key`。
6. **5 个畸形键条目分支进仓库**（原来只在临时探针里验过）：段数不符 / 首段
   `0xFFFF` / 共享前缀大于上一个键 / 非法 UTF-8 / 空整键 —— 表驱动
   `test_malformed_key_entries_are_refused`，全部 `Corrupt` 且带页号。

**雷 2 的因果叙述订正（复审实测）**：先前写"内部键被前缀压缩 ⇒ 边界值**静默少查到**"
不成立——**对称地**压（写读两侧都压）时，400 个键的逐边界查询**一条没少**；只压写侧
（读侧按整键解）时是**当场硬报错**，不是静默少查。真正的护栏是 ①**格式选择**（内部结点
只存整键）②**读侧硬报错**（`Corrupt`），不是"压了就少查"。代码/计划/测试里的表述都按这条
改了。

**测试**：`tests/test_btree_file.py` 51 → **61**；全量 **2429 → 2439 passed**（本轮净增 10）。
另外更正一处事实：盘上的 v1 索引文件实测 **163 个**（`build/` 下 10 个库），另
`data/mm_demo` 的 **19 个**在本次量测里已重建为 v2——原稿"约 200 个"是估的，不是数的。

---

## 完成标准（12 个 Task 全部落完之后，逐条核）

| # | 标准 | 怎么核 |
|---|---|---|
| 1 | **`commit_format 2` 的六件事全在** | `git grep -n "SDB\\\\x02\|SDB\\\\x01\|repair" src/` + `build/mm_real_v3` 之外的临时库重开一次 |
| 2 | 全量测试 **一条不红、只多不少** | **⚠️ 全篇的绝对条数（`2163 → 2171 → … → 2237`）已作废，不再作为验收依据**：它们是写作时按"每 Task 增几条"算的，而两轮审查各加了若干用例，链条已经位移（总审查实测净增 **76**，而非声明求和得到的 74）。**唯一验收口径**：`python -m pytest -q` 全绿，且条数 = **执行当时的基线 + 本 Task 实测净增**（每个 Task 的 `Expected` 只是参考值，跑出来不一样**不算失败**，但**必须在报告里记下实际数与差额**） |
| 3 | **变异锚点全部新鲜** | `python -m pytest -q tests/test_mutation_anchors.py`（36 个脚本逐个 `--check`） |
| 4 | **文档引用不悬空** | `python scripts/check_doc_references.py` → 悬空 0 |
| 5 | `AS OF 0 == 默认读` | **`BLOCKED`**：要"有回填行的库"（迁移归 spec-6）。本轮只落"新库上 `s=0` 为空" |
| 6 | **H3 的 (born, dead) 逐条一致** | `temporality_gaps() == ()`，且两条**反向**用例（改向量 born / 改向量 dead）都红过 |
| 7 | **§12-3 的复活判据先红后绿** | 第一次跑 `_pause_after_flip` 那条用例必须看到 **活行 == 2**；T-b 落完之后 **== 1** |
| 8 | **索引压缩达标** | **按两条路径分开核**（D-41 实测；**不再是"`BLOCKED` + 只核 190.6"**）：**重建路径达成**——`user.src_id` **47.1 B/条**、19 棵合计 **23.89 MiB**（`≤60` / `≤40 MiB` 都过）；**增量随机插入路径只达成 MiB**——**64.5 B/条**（`≤60` **未达成**，差 7.5%）、合计 **33.06 MiB**（`≤40` 过）。核数用计划内联的只读测量（`glob` + `getsize` + 从文件头解 `order` 后 `stats()`），**`order` 必须从页头读**（默认 64 读 order=32/255 的树会抛 `UnsupportedFormat`）。⚠️ **不许**用 `scripts/measure_index_rebuild.py`（只输出毫秒、要求 v2 库的 `segments/manifest.json`、19 棵 `.btree` 根本不碰） |
| 9 | **`data/mm_demo` 已重建** | 它的 `commit.json` 是 `format_version: 2`；其余 12 个 v1 库不重建（报告里写一句） |

## 明确不做（本轮）

| 不做 | 为什么 |
|---|---|
| `AS OF` / `IN WINDOW` / `IN workspace` 的**语法与 CLI** | `DECISIONS` **D-08**：归 spec-3 / spec-4 的 plan。本计划只做引擎层 `read_at(seq)` |
| `mm-history` 之外的 11 条新命令 | 归 spec-3 的 plan（本计划只加 `mm-history`，并同步六处清单） |
| **从 raw 重建**（迁移、`seq=0` 基线行、装载顺序规格、D11） | `DECISIONS` **D-09**：归 spec-6 的 plan |
| **有序 run** 与 `INDEX_WRITERS` | `DECISIONS` **D-06**：本轮只写条款；空集判据恒真（charter §9 原则 2） |
| `min(seq)` 与 FTS5 | 无载体（spec-5 的 plan 未写），归那里 |
| **边投影的时间旅行** | spec-1 §11：边墓碑**连 `seq` 都没有**（`<I` 4 B） |
| `format_version 3+` / 空间回收 / 段级重写 | spec-1 §11（H10 只写条款） |
| `verify()` 的签名扩展（`scope` / `integrity`） | 归 spec-2 的 plan |
| `purge` 的实现 | 只写条款（spec-3 §9） |

## 文件结构（全貌）

① 批的四个新测试文件见上；**全 12 个 Task 的完整清单**：

| 新增 | 职责 |
|---|---|
| `tests/test_vector_ids.py`（T-a） | `vectors.ids` 记录契约、`born_seq`、v0 拒绝 |
| `tests/test_versions_log.py`（T-c） | `versions.log` + `versions-by-key.tsv` |
| `tests/test_vector_dead_log.py`（T-d） | `vector_dead.log`、删旧键 |
| `tests/test_commit_point.py`（T-e） | `committed_rows` / `source_commit_seq` / 翻版 |
| `tests/test_row_temporality.py`（T-f） | 行级 born/dead、向量/行对拍 |
| `tests/test_as_of.py`（T-g） | `read_raw` / `read_at` / `s=0` |
| `tests/test_visibility.py`（T-h） | 可见性水位 |
| `tests/test_history.py`（T-i） | `history_of` |
| `tests/test_mm_lock.py`（T-j） | 目录锁四点 |
| `tests/test_snapshot.py`（T-k） | `snapshot` 时序 |

**修改**：`src/sentidb/multimodel.py`（每个 Task 都动它）、`storage/row_segment.py`（T-b/T-f）、`storage/graph_segment.py`（T-b/T-g）、`storage/segment_kind.py`（异常类）、`storage/lockfile.py`（T-j）、`index/btree_file.py`（T-l）、`cli.py`（T-i）、`tests/test_unified_commit.py` / `test_batch_commit.py` / `test_edge_tombstones.py`（既有断言，逐个在对应 Task 里说明理由）、`scripts/mutation_line5_task5_multimodel.py` / `mutation_line5_task9_unified_commit.py` / `mutation_line5_task17_batch.py`（锚点）。

## 变异锚点：T-a 不许碰的三行

`scripts/mutation_line5_task9_unified_commit.py` 锚着下面这段**逐字文本**：

```python
        version = payload.get("format_version")
        if version != COMMIT_FORMAT:
```

⇒ **`COMMIT_FORMAT` 这个名字不许改名、不许内联**（本 Task 正好不改版本号，天然安全）。另外 `_Committed(` 的构造点（`multimodel.py:1894` 与 `:1942`）都在锚点里，**加字段可以，改调用形状要重跑 `--check`**。

---

## 实施中发现的问题（执行本计划时，凡发现计划本身有缺陷，一律追加到本节）

### 1. T-a 与 T-e 的 `seq` 分配器次序（2026-10-25，写计划时发现）

carryover §8 把 `next_seq` 排在 **T-e**，而 **T-a** 的 `born_seq` 定义是"写它的那一次提交的 `seq`"——**没有 `next_seq` 就没有 `seq` 可写**；同理判据 2 的 `born_seq <= head` 要 `head`，而 `head` 也在 T-e。

处置：**`next_seq` 与 `head` 两个 `seq` 读数提前到 T-a**（它们本来就是"提交点的读数"），**T-e 只补 `committed_rows` / `source_commit_seq`**，并在 T-e 翻 `commit_format 2`。Task 序不变。已加 **`DECISIONS` D-28** 登记这次移动（D-15 的"四键"原文与新分工不并存 ⇒ 必须有一条新裁定，否则就是两份真值）。

### 2. 计划里引用的只读口当时**不存在**（2026-10-25，写计划时实测）

Step 1 的用例用过 `store.committed_head`。实测 `src/` 里 `head` / `next_seq` / `committed_head` **一个都没有**（`dir(MultiModelStore)` 里 seq 相关为空列表），`SUPPORTED_COMMIT_FORMAT` 也不存在。**已全部改正**：只读口统一叫 `head` / `next_seq`，且明确"**要在本 Task 里造**"；那条死 import 已删。

### 3. "重建命令"没有名字（2026-10-25，审查 T-a 时发现）

spec-1 §3.4 只说"报错时给出重建命令"，但今天的 `cli.py` 19 条子命令里**没有 mm 重建**（D-09 把重建推给 spec-6 的 plan）。可落实的只有两条脚本：`python scripts/make_mm_demo.py <dir> --force` 与 `scripts/migrate_line5_task14.py`。

**本计划的处置**：断言只要求消息里**含"重建"**且含 `UNSUPPORTED_FORMAT`（不钉具体命令）——因为**钉哪一条是 spec-6 的决定**。⇒ 这一格是 `BLOCKED（重建命令归 spec-6 的 plan）`，**执行时不许自己编一条命令**；若 spec-6 的 plan 先落地，回来把它改成那条命令。**`assert "重建" in text` 这条断言本身是弱判据**（"无法重建"也能过），所以它**不单独作为判据**——同一条用例的硬判据是 `UNSUPPORTED_FORMAT` + `DID NOT RAISE`。

### 4. 盘上 13 个 v1 库的处置（2026-10-25，审查 T-a 时发现）

`build/**` 逐个数过：**11 个**；连同 `data/mm_demo` 与 `_scratch/bench_mm` 共 **13 个 `commit.json` 全是 `format_version: 1`**。好消息：`tests/` 里**没有一处**打开它们（`test_loader_seal.py:453` 是往 tmp 里新建）。坏消息：README 的 `mm-hybrid --store data/mm_demo` 在 **T-e 翻版之后**会立刻红，而 `make_mm_demo.py` 不覆盖已存在目录。

**处置**：**T-e 的提交步骤里**必须加一步"重建 `data/mm_demo`：`python scripts/make_mm_demo.py data/mm_demo --force`"，并在 T-e 的 Step 里写明。**本 Task（T-a）不动版本号，所以不需要重建。**

### 5. `AS OF 0 == 默认读` 在本轮**不可判**（2026-10-25，写 T-g 时发现）

spec-1 §12-1 把"`AS OF 0 == 默认读`"列为 D-2 的唯一守卫。但**本轮所有库都是新库**：第一笔提交就是 `seq = 1`，`seq = 0` 只留给迁移基线 ⇒ **新库上 `s = 0` 是空的**，那条判据**不该成立**。

**处置**：T-g 只断言"新库上 `s=0` 为空且严格少于默认读"，并把完整判据标 **`BLOCKED：要等"有回填行的库"`**（迁移按 **D-09** 归 spec-6 的 plan）。**不许**为了让它是绿的而把 `born_seq > 0` 的新行也算进 `s = 0`——那正好是 D-2 要防的假绿。

### 6. T-i 的"版本按 `seq` 排"在常规夹具上抓不到（2026-10-25，写 T-i 时发现）

三版顺序写成 `v1 → v2 → v3` 时，**行号顺序与 `seq` 顺序同向** ⇒ "按 `start_row` 排"的实现也能过。

**处置**：T-i 的 Step 5 已写明——**夹具要让两版的行号顺序与 `seq` 顺序相反**（例如同一 `(kind, src_id)` 的旧版行号比新版大，只有在"先写 A、后写 B、再改 A"这种交错里才会出现）。若造不出这种夹具，这一格要如实标"该变异**预期存活**"，不许假装杀掉。

### 7. T-l 的投影算式假设了"压缩比能到 3.18×"（2026-10-25，写 T-l 时发现）

`test_the_nineteen_trees_fit_in_forty_mib_after_compression` 是**外推**（`118,383,680 / (190.6/60) ≈ 37.3 MB`），不是实测。它成立的**前提**是"19 棵的压缩比都与 `user.src_id` 同量级"——而 `idx-comment-*` 的键更长、`idx-*_count` 的键更短，压缩比**不会相同**。

**处置**：这条判据只能当"**外推上界**"，**不许**当成实测结论写进报告。真正要报的数必须来自**计划内联的只读测量**（`glob` + `getsize` + 从页头解 `order` 后 `stats()`，见 T-l Step 3）对 `build/mm_real_v3/mm` 的读数（T-l2 已实测：重建路径 23.89 MiB / 增量路径 33.06 MiB，见 D-41）。若实测超 40 MiB ⇒ 这条红，**不许**改判据的门槛迁就实现。⚠️ **全计划只有一个口径**：`scripts/measure_index_rebuild.py` **不适用**（它只有 `--data-dir`、要求 v2 库的 `segments/manifest.json`、只输出毫秒、19 棵 `.btree` 根本不碰）——T-l 的 Files 段、Step 3、完成标准 #8 与本处四处说法一致，**没有"必须用它"的那一处**。

### 8. T-j 的"同进程重入"与"两进程同时开"是两条相反的要求（2026-10-25，写 T-j 时发现）

§10.2 ① 要求"两进程同时开 ⇒ 后到者 `BUSY`"，而 `_recover` / `_begin` / `_commit_atomically` 三点接线意味着**同一个 store 对象**会在一次 `put` 里多次进出锁。

**处置**：`DataDirLock` 必须做成**可重入**的（`lock_depth` 计数），且"同进程"要按 **pid** 判定为"自己"而不是"另一个写者"。T-j 的实现第 4 条与它的用例都按这个写；**若实现成不可重入，`_begin` 会把自己的锁挡掉**，而那会在第一个 `put` 上就炸——所以它不会静默，但会浪费一轮。

> ⚠️ **2026-10-25 第二轮审查否决了这条的"按 pid 判为自己"**：实测同一进程里**第二个 `DataDirLock`（新文件对象）就该 `DataDirBusy`**（内核按**文件对象**记账，与是否同进程无关；`tests/test_lockfile.py:33-37` 正是靠这条绿着）。而且实测**一次 `release()` 就把 `held` 降为 False** ⇒ 今天的锁不计数。
> **订正**：重入只按 **`DataDirLock` 实例**判定（`depth>0` 时 `depth+=1` 并**跳过内核调用**，第二次 `_try_lock` 实测返回 `False`）；**pid 只用于"锁文件里记录的持有者是不是另一个活进程"，与重入无关**。**"按 pid 判为自己"这句作废。**

---

## 第二轮审查（6 份）与处置表 —— 2026-10-25

> 6 个 Task 审查者（T-g … T-l）共给出 **35 条阻断**。本节把每条落到"改什么 / 归谁"，
> **改之前先看这张表**，不要凭印象改。
> 三类处置：**[改判据]** 改计划自己的数字/夹具/断言即可；**[改设计]** 要动计划内的口径；
> **[BLOCKED·归某处]** 按 spec 自己的规矩挂起并点名承接方；**[待主控定]** 涉及 spec/偏好，**不许自行决定**。

### T-g（5）——`read_raw` + 引擎层 `read_at`

| 编号 | 处置 |
|---|---|
| B1 `AS OF 3` 与 `s > head` 报错冲突 | **[改判据]** 夹具在 delete 之后**再写一笔另一个 key**（`head=3`），`AS OF 3` 才合法；顺带让 `read_at(2)` 走谓词而不是 `seq == head` 快径 |
| B2 向量用**精确浮点相等** | **[改判据]** 改 `pytest.approx`（`0.1` 落盘是 float32 ⇒ `0.10000000149`） |
| B3 `all_keys` 是 spec 外的新公开口，且重开库时 `_rows` 为空 | **[改设计]** `all_keys()` **只放在 `read_at` 视图上**并钉死返回 `tuple`（按 `(kind,str(src_id))` 排序）；store 侧**不新增**；开段规则改为"只开**已存在**的行段（`create=False`）" |
| B4 视图的 `get_row` 没给 key→行号 | **[改设计]** `get_row` **扫段按 `PK_COLUMN` 匹配**；**不许**走 `_row_ids_of`（`delete_many` 会 `_unindex_row` ⇒ 死行在索引里已消失，D-20） |
| B5 `read_raw` 归属 + payload 口径 | **[改设计]** 新增 `RowSegment.read_raw(row_id)`（复用前缀校验、只去掉墓碑判断）；`row_segment.py` **写进 Files 与 `git add`**；契约：**返回 payload、不含 4 B 前缀** |

### T-h（3）——可见性水位

| 编号 | 处置 |
|---|---|
| B1 5 条用例里 4 条**永远绿不了**（`put` 没传 `_pause_before_commit=True`） | **[改判据]** 只给"在飞的那一笔"传 `pause=True`；`Expected: FAIL` 表改成 **4×`DID NOT RAISE` + 1×`AttributeError`** |
| B2 `committed_rows` 一次未被读 ⇒ T-e 依赖空转 | **[改设计]** 计数钉到 T-e：`uncommitted_rows = Σ_kind (rows_in(kind) − committed_rows[kind])`，并补一条"篡改 `committed_rows` ⇒ 读数必须变"的用例 |
| B3 把 `_row_ids_of` / `vector_live_rows` 标成"内部写路径"是错的 | **[改设计]** `_row_ids_of(key, *, include_pending)` 用显式参数：写路径传 `True`、`get_row` 传 `False` |

### T-i（6）——`mm-history`

| 编号 | 处置 |
|---|---|
| B1 `--app-db` 三处不一致、且无 app.db/session 基础设施 | **[BLOCKED·归 spec-3/4 的 plan]** 本 Task 只挂 `--store`；承接里写明"`--app-db` 与 session 同批留到角色/工作区 plan（spec-4 §6.1 已登记），本 Task **不加没人读的参数**" |
| B2 `commits.log` 只有写入口、没有读口 | **[改设计]** T-e 的 (0) 节补读口 `committed_at(seq) -> int | None`；T-i 依赖补 **T-e / T-f** |
| B3 **「区间」≠「版本」**（跨 key 合并 vs TSV 一行一 `src_id`） | **[改设计]** T-c 的合并条件收紧为"**同 kind + 同 key + 同 seq** + 行号接上"；T-f 的宽区间用例改用**同一 key** 造（或 `seq=0` 基线）；T-i 补一条 `put_many` 同 kind **两个不同实体** ⇒ **各一版** |
| B4 演示夹具 `build/mm_real_v3` 是 v1、T-e 后打不开、且在 `.gitignore` | **[改判据]** 删掉"可直接当夹具"；改成**手工演示步骤**并注明"须先用迁移重建为 v2；`seq=0` 基线归 spec-6" ⇒ 该格 **[BLOCKED·归 spec-6]**；测试一律 `tmp_path` |
| B5 摘要四字段只实现两个；`VersionView` 无字段表；"不吐正文"断言空转 | **[改设计]** 写死 `VersionView` 字段表（含 `kind`/`src_id`/`created_at`）；摘要 = spec 的四项；断言改成"字段集相等 **且** 正文串不出现在序列化结果里" |
| B6 CLI 交付物零判据 | **[改判据]** 加 1 条 `main(["mm-history",...])` + `capsys` 用例（退出码 0、三版、`digest` 出现、正文 `v1/v2/v3` 不出现）；输出形态**二选一**（只 `_table()` 或只 `--json`） |

### T-j（9）——目录锁

| 编号 | 处置 |
|---|---|
| 阻断-1 "开库即持锁"与 `lock_depth == 0` 互斥 | **[改设计]** 二选一钉死：(A) `__init__` 长持锁、`lock_depth` **只数嵌套节段**；(B) `lock_depth` 数全部 ⇒ 断言改 `== 1`。**推荐 A** |
| 阻断-2 `_begin` 的锁在成功路径无人释放 | **[改设计]** 写明"提交点换完 = 窗口结束、深度回基线"；补一条 `put` 成功后 `lock_depth == 0` |
| 阻断-3 可重入要"跳过内核调用"；**"pid=自己"作废** | **[改判据]** 按本节 #8 的订正改；补一条"同一实例 acquire×2 / release×2，第一次 release 后 `held` 仍真" |
| 阻断-4 第四条用例"子进程退 2"不可能 | **[改判据]** 子进程里 `except Busy: sys.exit(2)`，或改走 CLI + 退出码映射（后者见阻断-8） |
| 阻断-5 ④ 的两条用例杀不掉变异 | **[改设计]** ④ 的可实现语义改成"**取锁成功后**校验 pid：另一个活进程 ⇒ 释放并 `Busy`；死 pid ⇒ 接管并重写"；用例按此重造 |
| 阻断-6 ③ 的探针测不出"锁不互斥" | **[改设计]** 探针用**第二个文件对象**去抢同一 `_LOCK_OFFSET`：抢到 ⇒ `UnsupportedFormat`；顺序写死"先抢真锁（失败⇒`Busy`）→ 再做互斥探针" |
| 阻断-7 ② 无用例，且 T-k 的变异指向它 | **[改设计/改判据]** 二选一：`snapshot` 做**模块级入口**（自己取锁）⇒ T-j 加 ② 用例、T-k 变异指它；或明确"② 本轮不可判"并把 T-k 那条变异标**预期存活** |
| 阻断-8 `Busy` / 退出码 2 / 文件白名单三处对不上 | **[BLOCKED·退出码归 spec-3 的 plan]** `Busy` 落 `storage/segment_kind.py` 并进 Files；`cli.py` 的 2 映射**不在本 Task**，写 `BLOCKED` 并点名。`DataDirBusy` 与 `Busy` 的关系见 [待主控定] |
| 阻断-9 取锁层次与释放点没写 | **[改设计]** 三句话：`acquire` 在 `mkdir` 之后、**任何读盘之前**；`__init__` 整体 `try/except BaseException → release()`；`close()` 释放（幂等） |

### T-k（6）——`snapshot`

| 编号 | 处置 |
|---|---|
| B1 "已封存段"一半不存在（行段/向量段无 `sealed`） | **[改设计]** 只有 `<relation>.edges` 在 `GraphSegment.sealed` 时 `os.link`；其余**一律 `copy2`**；补一条**真封存图**的用例（断言 `st_ino` 相同 / `st_nlink == 2`） |
| B2 快照清单漏 `schema.json` 与 `.out/.in` | **[改判据]** 白名单 = `schema.json` + 全部 tracked 名字 + 每个 sealed 图的 `.out/.in`，`commit.json` **最后**；索引显式**不拷**并写理由 |
| B3 `source_commit_seq == 1` 与 spec §13 / T-e 冲突 | **[改判据]** 改成"`snapshot()` → `mark_rebuilt()` → 断言快照里**仍是 0**、活库已是 1"（这才能区分"冻结"与"碰巧相同"） |
| B4 `corpus_lineage` "跳过并记一条"= 永远绿、无落点 | **[BLOCKED·归 spec-6]** 本轮不做，写 `BLOCKED` 并点名；**不许**写成"跳过并记一条" |
| B5 "先拷 `commit.json`"的杀手不存在 | **[改判据]** 要么加快照内钩子在"段拷完、提交点未拷"那一格提交一笔；要么删该行并明写"单写者下不可观测" |
| B6 "snapshot 取锁"无接口无用例 | **[改设计]** 与 T-j 阻断-7 同一处裁定（模块级入口 ⇒ 有接口有用例） |

### T-l（6）——索引压缩

| 编号 | 处置 |
|---|---|
| B1 **`≤60 B/条` 在 `order=32` 上不可达**（实测地板 `4096/32 = 128`，要 `order ≥ 69`） | **[待主控定]** 二选一：① 改 spec §9 的目标（先提 `order` 再谈 60 B）；② 把 `INDEX_ORDER` 的改动划进 T-l 的 Files（它今天在 `multimodel.py`）。**我不自行决定** |
| B2 三个夹具/API 不存在 | **[改判据]** Step 1 写出**完整可运行**的构造器（收 `tmp_path`、返回 `(tree,path)`），字节用 `os.path.getsize`、条目用 `tree.stats()["entries"]` |
| B3 `≤40 MiB` 那条是**恒真算式** | **[改判据]** 换成实测：`sum(getsize(glob("idx-*.btree")))` 与逐棵 `bytes/entries`；外推式只留作文档注释 |
| B4 测量命令本身报错、脚本量错对象 | **[改判据]** 改成计划内联的只读测量（`glob` + `getsize` + `stats()`）；`measure_index_rebuild.py` **不适用**（只有 `--data-dir`、要 v2 库、只输出毫秒） |
| B5 改页格式会打红既有守卫 | **[改设计]** Files/白名单扩到 `multimodel.py` + `tests/test_relational_engine.py`；Step 4 改成"**保留坏页检测**、偏移按新格式现算"；写明 `mutation_line5_task3_btree_file.py --check` 由谁保持新鲜 |
| B6 旧索引文件（实测 163 个，10 个 `build/` 库）没处置 | **[改设计]** `MAGIC` 升 `SDBTREE2`、旧格式明确报错并要求 `rebuild_indexes()`；Step 3 先重建再测 |

### 三条要反过来动 spec / DECISIONS 的（**待主控定，不许自行改**）

| # | 内容 | 已验证？ |
|---|---|---|
| 1 | spec §9 的"键 32 B ⇒ 6.0×"是笔误（真实键 **78 B**）；且 `≤60 B/条` 需先提 `order` | ✅ 本轮实测：`PAGE_SIZE=4096`、`order=32` ⇒ 地板 128 B/条，要 `order ≥ 69` |
| 2 | spec §10.2 ④ 的"锁文件被删"在 Windows 上不可达（持有期间 `LOCK` 删不掉，`WinError 32`） | 由 T-j 审查实测 |
| 3 | spec §7 的"22% 覆盖声明"没有落点（承接句写了、Step 里没有） | 由 T-i 审查指出 |

> **D-29 已立**（spec-1 §4.2 的 `_recover` 那格作废，统一"截到 `lengths`"）；**D-28 已立**（`next_seq`/`head` 归 T-a）。这两条不必再动。

### 收口状态（2026-10-25，逐条改完之后）

**35 条阻断已处理 34 条**。其中 3 条经复核是**规则逼出来的、不需要人拍**，已就地落定：

| 原标 | 落定 | 依据 |
|---|---|---|
| T-j 阻断-8 的 `Busy` 与 `DataDirBusy` | **`class Busy(DataDirBusy, ValueError)`**（并存、不造第二个同义类） | **"守卫不许破"**：既有 `pytest.raises(DataDirBusy)` 与 `"已被占用"` 文案一条都不许红；而 doc 库与 `web.py` 都按 `DataDirBusy` 分支 |
| T-j 阻断-8 的退出码 `2` | **`BLOCKED·归 spec-3 的 plan`** | `cli.py` 今天 0 处退出码映射、且不在本 Task 的 Files 里 |
| T-j 阻断-7 / T-k B6 的失效模式 ② | **`预期存活（② 本轮不可判）`** | charter §9-2：**不许**把变异锚到一条不存在的用例上；而 `snapshot` 是实例方法时 ② 物理上测不出来 |

**真正剩下、必须人拍的只有 1 条**：

| # | 问题 | 为什么非人拍不可 |
|---|---|---|
| **1** | **`order` 提不提**（T-l 的 `≤60 B/条`） | 已实测：`PAGE_SIZE=4096 ÷ order=32` ⇒ **128 B/条是地板**，要 ≤60 需 `order ≥ 69`。而 `INDEX_ORDER` 在 `multimodel.py`、不在 T-l 的 Files ⇒ 要么**改 spec §9 的目标**，要么**把 `multimodel.py` 划进 Files**。这不是计划内部能自洽的事 |

**`snapshot` 入口形态**（实例方法 / 模块级）**不阻塞执行**：按实例方法写，只是 ② 记为不可判；若日后改成模块级入口，② 立刻可判（加一条用例 + 接上那条变异即可）。

---

## 裁定记录（2026-10-26，T-a/T-b 实施期）；**冲突一律按下表处置，执行者不许自行取舍**

> 依据 `DECISIONS.md` 末尾的分级：**一级** = spec 内部自相矛盾 / 措辞描述修复前状态 / 已被 supersede（可自行处置并登记）；
> **二级** = 改行为契约、放弃判据、引入未授权 API·格式（**停下报用户**）。

| 编号 | 冲突 | 裁定 | 级别 |
|---|---|---|---|
| **C1** | spec 说 `head` 可 `< next_seq−1`（"作废的号永久空洞"、§6.1"有空洞时严格小于"、§6.3 有注入空洞的判据）；而本模块写出的每个状态**恒等** | **行为不改**（`head` 仍从提交点读、**绝不**用 `next_seq−1` 反推）。**注释按事实写**：「本模块写出的状态恒差 1；但 `head` 必须从提交点读，因为**外来的或未来的**库可能有空洞（spec §6.1 允许）」。**不许**让注释否定 spec 的要求 | 一级 |
| **C2** | D-10 把 "v0" 定义成**无 `commit.json`**；代码把"有 `commit.json` 但 ids 缺 `born_seq`"也叫 v0 | 后者改称「**迁移基线之前**的库」，**不再用 "v0"** 这个名字（两名一物会让人以为它们同一分支） | 一级 |
| **C3** | 计划说"不许自己编重建命令（BLOCKED 归 spec-6）"；代码点名了 `migrate_line5_task14.py` | **保留点名**——该脚本**真实存在**且行为已核（`--keep` 对已存在目录会 `rmtree`）⇒ 不算"编"。**必须同时带安全话术**：「占位符只能是**新的空目录**，不要把现有库目录填进来；库落在 `<新空目录>/mm`；需要 `data/crawl/raw` 与 `data/relational.db`」 | 一级 |
| **C4** | 版本门抛裸 `ValueError`；计划要求 `UnsupportedFormat` | **改成 `UnsupportedFormat` + 重建提示**（已获用户批准）。理由：与 v0 / 缺 `born_seq` / 旧 `.del` 头三条同类情形**统一**（现在同一个"库读不了"有两种行为）；`UnsupportedFormat` 是 `ValueError` 子类 ⇒ 调用方无感；**M39 锚点锚在条件行、不在 `raise` 行** ⇒ 不破锚。补一条用例：`format_version: 3` ⇒ 断 `UnsupportedFormat`、消息含 `UNSUPPORTED_FORMAT` 与 `<新的空目录>`、且**不含** `<库目录>` | 二级（**已获批准**） |
| **C5** | 计划 3 处旧用例名 `…_refused_as_v0` | 已改为 `…_refused`（同批） | 一级 |
| **C6** | spec §3.2 契约表"截断对齐"行 vs 同节 ①/§6.2/D-29 | **已立 D-32**：那一行作废，统一"截到 `lengths`"；`n % size` 只判 `Corrupt`、**不参与截多少** | 一级 |
| **C7** | spec §3.2/§3.3 要求**删掉** `_load_edge_tombstones` 的"越界直接忽略"；计划把边段越界排给 T-g | 排期可以，但 **T-g 必须真的做**，且要标成"**spec 明文要求删的 lenient 分支**"，不许当可选优化。若 T-g 不做 ⇒ spec 要求落空 | 一级（排期） |
| **C8** | 计划 Expected-FAIL 表里 `…single_edge_tombstone_is_a_header_plus_four_bytes` | 真实名是 `test_an_edge_tombstone_is_a_header_plus_four_bytes`，已改（同批） | 一级 |

### T-b 剩余判据缺口（不阻塞 T-b 收口判定，但**必须补**，否则"加了东西没人守"）

| # | 缺口 | 补法 |
|---|---|---|
| 1 | **恒真**：`test_the_row_tombstone_file_starts_with_a_four_byte_header` 的 `assert isinstance(death_seq, int) and death_seq >= 0`（`<IQ` 的 u64 恒成立） | 删掉或换成有判别力的（例如断言等于该笔 `head`；`test_a_deleted_row_tombstone_records_the_committing_seq` 已覆盖该格） |
| 2 | `_recover` 的 `recovered_short` **"`lengths` 里有、盘上文件整个没了"** 分支无用例 | 删掉一个 tracked 文件 + 保留 `lengths` 键 ⇒ 开库后 `recovered_short` 含它 |
| 3 | **0 字节 `.del` 之后再次追加写头** 无用例（`_append_tombstone` 的 `st_size == 0` 分支只被"文件不存在"覆盖） | 回滚留下 0 字节 `.del` → 同一库再删一行 ⇒ 文件回到 `4+12` 且头正确 |
| 4 | **弱断言**：`assert path.name in text`（`rel-0001.rows` 是 `rel-0001.rows.del` 的子串 ⇒ 恒过） | 改成断完整 `del_path.name`（foreign-header 那两条已是正确写法） |
| 5 | `_write_row_only` 的 `death_seq` 无判据（单条 `put_row`、批里的 `RowOp`） | 造一条 `put_row` 覆盖 ⇒ 断 `.del` 里的 seq == 该笔 `head` |
| 6 | 边族"**删边后重开那条边仍死**"无 store 级用例 | 删一条边 → `close()` → 重开 → 端点邻居里没有它 |
| 7 | `_recover` 报错话术 over-claim（无条件写"`lengths` 里没有 {name}"，对**已提交 v2 `.del` 头损坏**不成立） | 按"是否在 `lengths` 里"分两句 |
| 8 | "不写任何字节"只对**被命中的那个文件**成立（`_recover` 按 `sorted(names)` 遍历，前面的孤儿尾会先被截） | 话术改成"**不再截这个文件**"，别宣称"整条开库路径一个字节没动" |
| 9 | 1–3 B 的旧 `.del` 残片仍被静默截 0（v1 没有完整记录可言，功能损失为零） | 记录为**已知边界**，在 `_recover` docstring 里写明，**不假装它被覆盖** |

---

## T-c … T-l 的计划缺陷清单（并发审查产出，**修计划时逐条勾**）

> 来源：2026-10-26 五个并发 workbuddy 审查（每个管两个 Task）。
> **两个"必红"类型已当场修掉**（T-g 的 `read_raw` 正文复制会打红 MUTR02 锚点；T-h 的 `_row_ids_of` 无默认值会打红 MUTM06 锚点），
> 其余在此登记。**修法是改计划，不是改 spec。**

### T-g（`read_raw` + 引擎层 `read_at`）

| # | 缺陷 | 修法 |
|---|---|---|
| ✅1 | **阻断**：`read_raw` 若复制 `read()` 正文 ⇒ MUTR02 锚点出现 2 次 ⇒ `--check` 退 1 | 已改为"`read()` 委托 `read_raw()`，正文只留一份"；四查④ 同时跑 task4 与 task9 |
| 2 | **4 B 前缀契约无判据**：用例只断 `before == after`，带不带前缀都成立 ⇒ 变异「返回 `_LEN.pack(ln)+blob`」存活，T-i 的 `n_bytes` 会静默多 4 | 加硬判据：`seg.append(b"abc")` ⇒ `seg.read_raw(0) == b"abc"` |
| 3 | 越界 `IndexError` 与 `create=False` 都只在正文里、无判据 | 各加一条（`read_raw("answer",0)` ⇒ `FileNotFoundError` 且**不生成** `answer.rows`） |
| 4 | **自相矛盾**：`get_row` 说"与 `all_rows` 同一路"，但 `all_rows` 经 `_row_at` **跳过墓碑行**，而同句又要"`AS OF 1` 读到被删那行" | 改成"按 `PK_COLUMN` 扫段、用 **`read_raw` 取字节（绕过墓碑）**，再按 (born,dead) 谓词筛" |
| 5 | `seq == head` 复用默认读会**看见本批**（事务中 head 未前进），与 T-h 冲突 | 复用的必须是**提交点口径**的读（T-h 的 `read_committed()`），或删掉这条优化 |
| 6 | 读动作仍会建空段：只给 `all_keys()` 钉了 `create=False`，`get_row`/`get_vector` 没钉 | 三个取数口共用"只开已存在段"的访问器 |
| 7 | **冲突**：要求边墓碑越界报 `Corrupt`，但 `GraphSegment(create=True)` **不清** `.del`（与行段相反）⇒ 重建段之后边号必然越界 ⇒ 那个库**永久打不开** | 补补偿动作（`GraphSegment(create=True)` 也清 `.del`，或越界只在 `create=False` 时报错），并列出受影响的既有用例 |
| 8 | 依赖漏 **T-b**（边墓碑那笔活）与 **T-c**（替换 `_read_row_ignoring_tombstones`） | 补 |

### T-h（可见性水位）

| # | 缺陷 | 修法 |
|---|---|---|
| ✅1 | **阻断**：`_row_ids_of(key, *, include_pending)` 无默认值 ⇒ `_write_row_only` 那行（MUTM06 锚点原文）失去匹配 ⇒ `--check` 退 1 | 已改为 **`include_pending: bool = True`**，三处写路径一字不动，只有 `get_row` 传 `False`；四查④ 加跑 task5 |
| 2 | 墓碑那半边**默认放空**（"要么加钩子加用例，要么记无判据"）⇒ 等于没有杀手 | 删掉逃生口：`delete_many` 加 `_pause_before_commit` + 一条"删后未提交时 `read_committed().keys()` 里那行仍在" |
| 3 | **FAIL 表与自己打架**：表说 4 条红成 `DID NOT RAISE`，下面注释又说修好后该红在 `AttributeError`；夹具已 `pause=True` ⇒ 实际是 `AttributeError` | 整列改成 `AttributeError`，并说明"`AttributeError` 证明哨兵**真的到过**" |
| 4 | **恒真**：`assert state.uncommitted_rows >= 0` | 改 `== 1` 或删（只留"不抛"） |
| 5 | **用例名不副实**：docstring 说"长/短两批都报 1"，代码只写一行长行 | 两批都写，或改 docstring 说实情 |
| 6 | **kind 枚举口径漏了"全新 kind"**：事务中第一次写的 kind 在 `_committed.lengths` 里没有键 ⇒ `uncommitted_rows` 少算、`read_uncommitted().keys()` 看不见它 | 枚举 `set(_committed.lengths) | set(_pending)` 里以 `.rows` 结尾的键，仍只 `create=False` 打开 |
| 7 | 依赖漏 **T-c**（`Σ _pending_versions[].n_rows` 是 T-c 的交付物） | 补 |

### 这两节引出的跨 Task 冲突（**待上游裁定，不许执行者自行取舍**）

| # | 冲突 | 现状 |
|---|---|---|
| X1 | **计数基线互相矛盾**：T-e 同节既写 `2194+12=2206`、又写"仍是 `2204 passed`"；T-f 按 2204 起算 ⇒ T-g 的 2219 / T-h 的 2224 / T-i 的 2230 全建在差 2 的基线上 | 计划已声明"绝对条数作废、按当时基线 + 实测净增"，但各节数字未清。**2026-10-31 已清**：10 处 `Expected` 与各节四查的绝对条数一律改成「基线 + 实测净增」 |
| X2 | **`get_row` 的可见性口径**：`include_pending=False` 只改"走索引"那一支；**无索引时**走全表扫 + `_row_at` 直接读段字节，照样看见本批 ⇒ 同一份数据"有索引/无索引"两种可见性 | 需一句裁定（是否强制走"提交点截断的字节 + `read_raw`"） |
| X3 | **向量半边**：`vector_live_rows` 保持现状 ⇒ `get_vector` 默认读**仍含本批**，与行半边（走提交点）口径不同，且无判据 | 需裁定：向量默认读是否也改走提交点 |
| X4 | **`s = 0`**：spec §6.1"回填快照、不是空" vs 计划"新库上 `s=0` 是空的" | 已标 `BLOCKED`（归 spec-6），记录在案 |
| X5 | **边墓碑越界 vs `create=True` 不清 `.del`**（同 T-g #7） | 需裁定补偿动作 |

---

## 五份并发审查的裁定（2026-10-26）——**执行时以本节为准，覆盖各 Task 正文原句**

依据：spec 是契约来源；`DECISIONS` 可 supersede 但须登记；**索引与一切派生结构不可信**；
**默认读只看提交点**（spec §10.1）；**写路径必须看见本批**（Task 17）；字节格式变更照既有先例
（`SDB\x02`、`commit_format 2`）走"升版 + 明确报错 + 从 raw 重建"。

### 一、已裁定（不必再问）

| # | 冲突 | 裁定 |
|---|---|---|
| **Z1** | T-k `report` 模式 ①禁写／②只跳过截断／③落 `SNAPSHOT.json` | **做 ②＋①**：快照与活库**共享 inode**，可写就等于把快照变成活库的写入口 ⇒ `report` 下 `_begin()` 直接抛。**③ 不做**（新增未授权文件格式）⇒ `BLOCKED`。⚠️ **已被 D-43 撤销**：③ `SNAPSHOT.json` **已采纳**（理由：防打开快照时按 truncate 截活库 inode）；见 `DECISIONS.md` D-43 |
| **Z2** | T-k "snapshot 取不到锁 ⇒ `Busy`" vs "snapshot 不取锁=预期存活" | **`snapshot()` 不另取锁**：由**已持锁的 store** 调用；"有写者即拒绝"针对**开库**。删掉 Step 2 那句；该变异标**预期存活** |
| **Z3** | T-l `order ≥ 69`（满页）vs `≈98`（实测 70.3% 填充） | **以 70.3% 为准**：`B/条 = PAGE_SIZE/(0.703×order)` ⇒ 要 ≤60 需 **`order ≥ 98`**；69 是满页理论地板 |
| **Z4** | `MAGIC` 升 `SDBTREE2` 是否越权 | **升**：`_DEL v2` 与 `commit_format 2` 已两次同模式 ⇒ 同一契约的应用。须登记 `DECISIONS` 并进 `git add` |
| **Z5** | `read_at(s).get_row` 走不走索引 | **视图一律不走索引**：按 `PK_COLUMN` 扫段 + **`read_raw`（绕过墓碑）** + `(born,dead)` 谓词筛。索引是派生结构，`delete_many` 还会 `_unindex_row` 下掉死行 |
| **Z6** | 向量半边默认读仍含本批 | **加"提交点口径"的向量读法**供 `read_committed()`/`read_at`；**`vector_live_rows()` 保持现状**给写路径。两个口径各自有主 |
| **Z7** | 全篇绝对条数互相矛盾（实测 collect **2200**） | **绝对条数一律作废**：每 Task 只写"当时基线 + 实测净增" |
| **Z8** | `M DECISIONS.md` 白名单写法 | "白名单 = 本 Task 的文件 + **若按 Z4/Z15 等一级登记改了 `DECISIONS.md` 则加上它**" |
| **Z9** | T-e 版本门（C4） | **改 `UnsupportedFormat`**，消息含 `格式版本不认识` + `UNSUPPORTED_FORMAT` + 重建提示。`UnsupportedFormat` 是 `ValueError` 子类 ⇒ 调用方无感；**M39 锚在条件行** ⇒ 不破锚。Step 3 补"`match="格式版本不认识"` 那条不许丢" |
| **Z10** | T-j 的 `Busy` 谁来抛 | **mm 必须转抛** `except DataDirBusy as exc: raise Busy(str(exc)) from exc`。否则 `Busy` 是 `DataDirBusy` 子类，`pytest.raises(Busy)` 与子进程 `except Busy` 都抓不到父类 ⇒ 退 1 而断言 `==2` **恒红**。**不许**在 lockfile 改抛 Busy（会造 `segment_kind ↔ lockfile` 循环） |
| **Z11** | `.tsv` 截到"最后一个 `\n`"（spec:262）vs "截到 `lengths`"（spec:235/D-29/D-32） | **截到 `lengths`**。`\n` 降级为**校验手段**：`lengths` 落在行中间 ⇒ `Corrupt`，不按它截 |
| **Z12** | v2 删键 vs `format_version=1` 就删（"v1 缺键"中间态） | **按 D-19 同笔删键**；v1 读到旧键**容忍当空集**。代价：v1 老数组**非空**时死向量复活 ⇒ "转段"入口归 **spec-6**，标 `BLOCKED`。今天 `build/` 该数组是 `[]` ⇒ 影响为零 |
| **Z13** | 同一笔同 key 两版算 1 还是 2 | **算 2 版**：T-c 记一条 `n_rows=2`，**T-i 展开成 2 条**（`seq` 同、`digest` 异）。与 T-f 的 2 宽区间用例一致 |
| **Z14** | `_pending_versions` 何时清空 | **`_commit_atomically()` 与 `_rollback()` 两处都 clear**。不清回滚路径 ⇒ 下一笔把已回滚的版本行写进事实来源，而 `verify()` 不看 `versions.log` ⇒ **绿着错、无判据** |
| **Z15** | 探针遇"平台不支持"（`supported=False` 时 `_try_lock` 返回 True） | **先看 `supported`；`False` ⇒ 直接 `UNSUPPORTED_FORMAT`**。静默降级成"无锁"比拒绝更糟（§10.2①"不许降级"）。与 lockfile 给 doc 库的旧行为不同 ⇒ **必须登记 `DECISIONS`** |
| **Z16** | T-j (A) 长持锁让"三个接线点"变装饰 | **(A) 只作 `lock_depth` 的计数口径**：三点**各自进出**（可重入、不自锁），开库**不搞长持锁** |
| **Z17** | T-i `--store` 存在性探针放哪 | 放进 **`_check_args`（开库前）**。放 handler 没用（`__init__` 已 `mkdir`）。用例断"**非零 + 子目录没被建出**" |
| **Z18** | T-j pid 判定顺序 | 钉在 **`_try_lock` 成功后、`_write_holder` 之前**（`acquire` 拿到锁立刻写自己的 pid ⇒ 之后只能读到自己）。夹具写 **`pid=999999`**，并写明"解析失败"的判定 |

### 二、各 Task 必修项（一条一句）

**T-c**：① `comment` 夹具会当场 `ValueError`（`DEFAULT_SCHEMA` **没有 comment**）⇒ 换 `answer`/`question`/`pin` 或 `create(schema=…+comment)`；② `Files`/`git add`/四查③ **三处都漏 `tests/test_unified_commit.py`**（真正会红的是 `recovered_tails` 那两条 kill 用例）；③ 清空按 **Z14**；④ 排序键**加上 `start_row`**；⑤ `.tsv` 截断按 **Z11**；⑥ `version_records()` 的 `kind` 是**名字**不是码，写死；⑦ 计划里那三个字节数**全错**（该夹具两边都是 5 条 / 85 B、`lengths` 相等）⇒ **不要放宽 `lengths` 比较**；⑧ 变异锚点插入点要钉死（插在 `_note` 之后会**同时**打断 M01）；⑨ `Corrupt` **不是 T-b 才建的**（早有、4 处引用）。

**T-d**：① `4 failed / 1 passed` **是错读数**——"老数组当空集"那条**今天就是红的**；② 必须有一条**真走 store 开库路径**的截断用例；③ 缓存槽两处自相矛盾要统一并决定 M08 是否重锚；④ `_kill_vector_row` 要**幂等**；⑤ 删 `vector_live_rows` 那段时**要保留** `del self._vector_live[key]`（两句不是一句）；⑥ 二十来处行号漂移按函数名重写。

**T-e**：按 **Z9**；用例数 **9** 条不是 7；`commits.log` 要断"**重开后仍可读**"；`_tracked_names()` 加它**必须放在 `if is_file()` 那一格**（否则空目录分支 `stat()` 抛 `FileNotFoundError`）；`dataclasses.replace` 用不了 ⇒ **直接赋值**；两条恒真删掉，"三时间轴互不相同"要有**真的比较**。

**T-f**：① `row_dead_seq` 改**三级取数**（已开段 → `RowSegment(path, **create=False**)` → `None`）；"只用已打开段"是过度收缩，会让两条用例在**正确实现上恒红**；② `Files`/`git add`/白名单**必须加** `tests/test_unified_commit.py` 与 `tests/test_row_segment.py`，`_rows_of` 的 `pop(kind, ())` 改 `{}`；③ 点名新增 **`RowSegment.death_seq_of(row_id)`**（`is_tombstoned` 只回 bool）；④ **行侧 dead = `row_dead_seq(...)`**，`vector_dead_records()` 只用于**向量侧**（否则就是"向量死表跟自己比"= 恒真）；⑤ 对拍枚举来源**从 `versions-by-key.tsv` 的 key 集合起**；⑥ **规定差异文案格式**（每条以 `born: `/`dead: ` 开头）；⑦ 依赖补 **T-a**。

**T-i**：① "`n_rows>1` 展开 N 版"的锚点**错了**（指向 T-f 那条、它从不调 `history_of`）⇒ 在 `test_history.py` **自建**；② 探针按 **Z17**；③ 两处恒真改写；④ 变异表"seq 与行序同向抓不到"⇒ **夹具先占掉行 0/1**，或标预期存活；⑤ 依赖补"`read_raw` 要能取**死行**"。

**T-j**：按 **Z10/Z15/Z16/Z18**；补两条用例进 Step 1（`put` 成功后 `lock_depth == 0`；同实例 `acquire×2 / release×2`），`Expected` 改 **7**；FAIL 表第 5 行今天红在 **`DID NOT RAISE`**；"活 pid ⇒ BUSY"那条要**先 `close()` 放掉内核锁**；依赖补 **T-c**；"mm 一个构造失败释放的守卫都没有"**不成立**。

**T-k**：按 **Z1/Z2**；**补"真封存图"用例**（`put_edge` + `seal_graph` ⇒ `st_ino` 同、`st_nlink == 2`、`.out/.in` 都在且 inode 不同、`graph_gaps() == ()`）；**删掉"漏 `.out/.in` ⇒ `graph_gaps` 报缺 CSR"这句错话**（两份都缺 ⇒ 未封存 ⇒ 返回 `()`，漏拷**静默**）；删掉"先拷 `commit.json`"那条变异；`verify()` 断言写死"**非空且只含 `index:` 类**"；打开快照会写 `<snap>/LOCK` ⇒ 哈希排除 `LOCK` 或明写"在 `opened` 之前算"。

**T-l**：按 **Z3/Z4**；测量命令**从文件头解 `order`**（缺省 64、真库 32 ⇒ **必崩**），"只读"说法改掉（`r+b`、`close()` 还 `fsync`）；四条常量断言换**读 `INDEX_ORDER` 做关系式** + 现算 + 缺库 `skip`；重建可复现夹具 **≥200 行**并断 `stats()["leaves"] > 1`；`Files`/白名单扩到 `multimodel.py` + `tests/test_relational_engine.py`，四查④ 改"**保留坏页检测、偏移按新格式现算**"；`u8` 前缀**不要**写"≤32 B"守卫。

### 三、U1 / U2 —— **已裁定**（原为"待用户"，2026-10-26 主控裁定，理由见下）

**U1：把 T-l 拆成两笔，本轮只做 T-l1。**

先看算术（这一步是判据的关键，**我先前给的 `order ≥ 98` 是错的**）：
`user.src_id` 的键是 `["user","<32hex>","<32hex>"]` = **78 B**（同一个 `src_id` 写了两遍）。
`B/条 ≈ 4096 / (填充率 × order)`；`order=32`、实测填充 **0.703** ⇒ 182 B/条（实测 190.6，吻合）。
要 `≤60 B/条` ⇒ `填充率 × order ≥ 68.3` ⇒ 满页假设下 `order ≥ 69`、按实测填充要 `≈98`。
**但 98 条 × (78+8+4) ≈ 8.8 KB ≫ 4096 ⇒ 页根本装不下。**
⇒ **只要键还是 78 B，`≤60 B/条` 在 4096 字节页里数学上无解，与 `order` 取多少无关。**
真正的解法**必须先缩键**：`src_id` 只存一次 ⇒ 78 → **约 45 B**；此时 `45+8+4 = 57 B/条`、
`4096/57 ≈ 71 条/页`、填充 0.703 ⇒ `order ≈ 101`（仍偏高），填充 0.85 ⇒ `order ≈ 84`。
**缩键是必要条件，提 `order` 是另一件事，两者叠加才谈得上 60 B。**

| | **T-l1（本轮做）** | **T-l2（本轮不做，`BLOCKED`）** |
|---|---|---|
| 内容 | 键编码去重（78→~45）+ 页内前缀压缩 + 重建确定化 + `MAGIC` 升 `SDBTREE2` + 真库读数 | 提 `INDEX_ORDER`（连带改 `multimodel.py` 的 `INDEX_ORDER`、页几何、`test_relational_engine.py` 的推导、**30 条变异锚点**、坏页检测的写死偏移） |
| 判据 | **实测读数**：19 棵总量与 B/条，与今天对比给出**降幅**（**不写** `≤60` 的硬断言） | `≤60 B/条` / `≤40 MiB` 的硬断言 |
| 风险面 | 只碰 `btree_file.py` + `test_btree_file.py`；**页头布局不变** ⇒ 坏页检测那 4 个偏移（32/33/45/49）大概率不用动 | 碰 5 个文件 + 30 条锚点 |
| 级别 | 一级（`MAGIC` 升版有 `SDB\x02`、`commit_format 2` 两个先例） | **二级**（改页几何 = 改可观察格式契约），等用户 |

**拆分理由**：T-l1 单独就能拿到"约 44% 的体积降幅"（78→45）且**可以立刻量出来**；
而 `≤60 B/条` 这个目标**应该由数据倒推、不该先写死**——原写法先定 60 再回头改页格式去够，是本末倒置。

**U2：`report` 模式下禁写（`_begin()` 直接抛）；不落 `SNAPSHOT.json`。**

> ⚠️ **末句「不落 `SNAPSHOT.json`」已被 D-43 撤销**（2026-10-31）：现在 `snapshot()` **落**它、
> `report` 模式**不落**它，`__init__` 见到标记就强制 `recover="report"`。撤销的理由只有一条：
> **防打开快照时按 truncate 截活库的 inode**——下半段"共享 inode"的推理正是它的依据。

理由（只有一条，但足够）：`snapshot()` 对**已封存段用 `os.link`** ⇒ 快照与活库**共享 inode**。
若 `report` 允许写：往快照 `put` 一行 ⇒ 字节**追加到活库那个 inode**；而活库 `commit.json` 没变
⇒ 活库下次 `_recover` 会把这段当**孤儿尾截掉**，或读到自己不该有的行。
**"只读快照"实际成了可写的活库入口**——`report` 模式存在的唯一目的就是"打开快照而不动字节"，允许写直接否掉它。
代价：`report` **今天没有任何调用者**（`recover=` 形参本身都是本轮才造）⇒ 禁写**零迁移成本**。
~~不做 ③（`SNAPSHOT.json`）：新增文件格式属二级，且会让"整目录哈希冻结"那条用例多一个不确定文件。~~
**已撤销（D-43）**：③ **采纳** `SNAPSHOT.json`。原两条理由都不成立——① 授权：用户本轮明示撤销；
② 冻结用例：标记文件在 `snapshot()` 里只写一次、内容恒定，它在用例第一次哈希**之前**就已存在，
逐字节比较照样成立。
