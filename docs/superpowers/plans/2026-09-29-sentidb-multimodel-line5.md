# 线 5：多模型存储引擎 —— 一个存储、三种模型、一个提交点

> **执行方式**：本计划由主控（我）亲自撰写；**执行交给 subagent**，每个 Task 一个。
> 每步必须有**行为判据**（见 spec §11），不许写成报告句。

**Goal:** 把关系与图从 SQLite 搬进自研存储，交付"一个存储引擎、三种数据模型、一套身份、一个提交点"，并让多模型查询端到端跑通。

**Spec（权威）:** `docs/superpowers/specs/2026-09-29-sentidb-multimodel-architecture.md`
**基线:** `master` @ `8d00085`，`1529 passed, 1 deselected`，分支 `feat/multimodel-engine`

---

## 执行基线

| | |
|---|---|
| 测试 | `python -m pytest -q`（约 65 秒） |
| 基线读数 | **`1529 passed, 1 deselected`** |
| 标准 | **"比上一步只多不少"**，既有用例**一条不删不放宽** |
| `data/` | gitignore，含真实个人信息与 cookie，**绝不入库** |

## 判据原则（spec §11，逐条落到每个 Task）

1. **行为句，不是报告句**——"报出 X"不算，"X 改变了 Y"才算
2. **建了的东西必须有调用方判据**——凡新增模块，至少一条用例证明它在主路径上被调用

   > **（2026-09-30 补：这一条必须用到**最外面那一层**——包括“这座库/这套引擎自己”。）**
   >
   > **现场**：本线 14 个 Task 全部交付时，`MultiModelStore` 在 `src/` 下**零调用方**
   > （`db.py:211` 那唯一一处是 docstring），`src/` 里 `.hybrid(` 也是零——
   > **而那一刻 1,983 条用例全绿**。库**里面**每个构件都老老实实有调用方判据
   > （B+ 树有、CSR 有），**唯独这座库本身没有**。
   >
   > **这不是第一次**：线 4 承诺过 `btree_file.py`、docstring 写着“已在计划末尾列为后续项”，
   > 而计划末尾并没有列它（见本计划 L657）——同形状的偏离，**两次**。
   >
   > **所以这条原则的判据要写成可数的读数**，不能写成“有调用方”这句话：
   >
   > ```bash
   > git grep -n "<新类型的名字>" -- src/
   > # 口径：命中行里**不算** docstring 与注释（那是“说明书提了一句”，不是调用方）
   > ```
   >
   > **非注释命中 ≥ 1，且这个数字进验收读数。** 操作步骤见 **Task 16 Step 1 / Step 3**。
3. **验收要能区分对错**——具体到"某一行的某一列等于一个从别处抄下来的值"
4. **真值来自独立实现**——SQLite 留作 oracle，只算真值不参与被测代码
5. **不许把推的当测的**——数字要么有实跑读数，要么标明推导
6. **实测数字必须连口径一起写**（spec §11 第 6 条，2026-09-29 因本线**两次**栽在
   "量过、但记的时候换了口径"上补）——"1 跳 40"不够，要写"第 1 跳**新增** 40"
   （现场：Task 5 的"增量比累计"、Task 7 的"恰好 k 步 vs 第 k 跳新可达"，见 G107/G110）。
   **"两个数比大小"的断言，必须写清两边各是哪一个量。**

7. **主控的自查块也未经实测——先核再用。**（2026-09-29，**Task 11 实测后回报**。）

   主控在动工前对 Task 11–14 做过一次自查（每节顶部的 ⚠️ 块）。**Task 11 实测后报告：
   那 20 条里有 8 条是错的**——两处是**事实错误**，至少一处是**"改正后仍然坏的判据"**：

   | 主控写的 | 实际 |
   |---|---|
   | `tests/conftest.py`（新） | **它已存在**（56 行） |
   | "只有 docstring 没有体 ⇒ 语法错误 ⇒ collection error" | **`def f(): """doc"""` 是合法 Python，pytest 会收集并**通过**它** ⇒ 是**"永远绿"**，不是"收集期报错"——**两者严重性正相反** |
   | 把 `spent <= len(rows)+3` 换成"两次同一种操作的增量相等 + `assert calls`" | **仍能被"调了 `selectivity_of` 却扔掉返回值"的实现过掉** |

   **所以：自查块的价值在于"指出去核哪些地方"，不在于"替你把那件事核完了"。**
   与样例代码同级——**先对着真实代码核一遍接口，再动手**；
   **发现自查块里哪条是错的，照样要记 `G` 条目并就地改正。**

   **Task 11 之后，Task 12/13/14 的自查块尚未经过任何实测。**
   按 Task 11 那次 40% 的错误率，**它们至少有一半是错的**——**不要因为"主控写得很确定"就跳过核对。**

   ### 主控事后对 Task 12/13/14 自查块做过一次**静态核验**（2026-09-30，同日）

   核的是**能静态检查的部分**（接口存不存在、签名是什么、文件在不在）：

   | Task | 可静态核的断言 | 结果 |
   |---|---|---|
   | 12 | `planner.estimate_rows` 不存在 | **成立** |
   | 12 | `replace_histogram_for_test` 不存在 | **成立** |
   | 12 | 直方图确实存在（`HISTOGRAM_BINS = 16`） | **成立** |
   | 13 | `out_neighbors` 返回 `EntityKey`（docstring 明写，引 spec §5.3.1） | **成立** |
   | 13 | `hybrid` / `explain` **都不存在**（本 Task 要自己加） | **成立** |
   | 14 | `tests/test_oracle.py` 已存在（202 行） | **成立** |
   | 14 | `SqliteOracle` 是**单表**的 | **成立** |
   | 14 | 它的 `query` 收 **AST** 不是 SQL 字符串 | **成立** |
   | 14 | 它的自测用例**已在模块级**（Task 10 改对了） | **成立** |

   **8/8 成立**——比 Task 11 那次好得多。

   **Task 12 实施后的实测补记**（2026-09-30，见 **G117**）：那三条静态断言**都对**，
   但这份核验清单**漏了"样例本身跑不跑得起来"**那一类——实测：Task 12 的样例收了
   一个**不存在的 `store` 夹具**、那个直方图的 `edges` 少一个端点（构造期就报错）、
   两个接口长在了**不该长的对象上**（应在统计快照上，不在 store 上）。
   而更高一级的那类错（"判据挡不住错实现"）也在：第一条判据只断"值 < 1.0"，
   一个"对所有认不出的字段返回 0.5"的实现照样过。
   **还有一条是这份自查块自己的事实错误**：⚠️ 块说"Task 11 的用例钉着那个默认值"，
   实测**不成立**（那条用例传的是显式注入，默认值一次都没被问到；把 `_every_row` 改成
   `0.333` 之后 Task 11 那 38 条一条都不红）。**结论：接口形状可以照自查块信，
   "有没有测试钉着它"这句话不能——要指名到用例，并当场看一眼那一行传了什么。**

   **但这份核验有一个明确的边界**：它只核了**接口形状**，
   **没有核"判据能不能被错误实现过掉"**——那一类只能靠**写一个错实现去撞**，
   而这正是 Task 11 那八处错里的**两处**所在。

   所以结论不变：**接口可以照自查块信，判据仍然要自己撞一遍。**
   另：`join.py` 里那句"本项目没有直方图"**已经被 Task 11 删掉了**（现在是假的），
   Task 12 不必再删。

## 文件结构

**新增**

| 文件 | 职责 |
|---|---|
| `src/sentidb/storage/segment_kind.py` | 段类型注册：向量 / 关系 / 图 / 索引，以及各自的文件后缀与派生结构 |
| `src/sentidb/identity.py` | `EntityKey`、各 kind 的 id 归一化、复合键的规范化形式 |
| `src/sentidb/index/btree_file.py` | **持久化 B+ 树**：结点页、分裂时的页分配、根结点变更 |
| `src/sentidb/storage/row_segment.py` | 关系段：追加式变长记录 `[u32 长度][payload]` + 墓碑 |
| `src/sentidb/storage/graph_segment.py` | 图段：定长边记录 + **封存时构建双向 CSR** |
| `src/sentidb/storage/csr.py` | CSR 构建与查找（出/入邻接） |
| `src/sentidb/multimodel.py` | `MultiModelStore`：`put(entity)` 三投影一次提交、`get(key)`、`verify(key)` |
| `src/sentidb/relational/executor.py` | 自研关系执行器：表扫描 / 索引扫 / 连接 / 投影 |
| `src/sentidb/graph/traverse.py` | 图遍历与递归（变长路径、最短路径） |
| `tests/test_oracle.py` | `SqliteOracle`：**只算真值**，不参与被测代码 |

**修改**

| 文件 | 改什么 |
|---|---|
| `src/sentidb/storage/segments.py` | 段表加 `kind` 字段；一次 `commit()` 覆盖全部类型 |
| `src/sentidb/storage/segment_store.py` | 按 kind 分派到对应的段实现 |
| `src/sentidb/db.py` | `doc_id` 的含义从"进库序号"改成 `EntityKey`；多模型查询入口 |
| `src/sentidb/relational/planner.py` | **接上执行**（不再是只打印的旁路） |
| `src/sentidb/relational/join.py` | 从"拼 SQL 交给 SQLite"改成**真的执行** |
| `src/sentidb/relational/store.py` | 退役（SQLite 包装），保留给 oracle 用 |
| `src/sentidb/optimizer/stats.py` | 直方图接给关系/连接估计 |
| `src/sentidb/cli.py` | 多模型查询入口 + `verify` |
| `README.md` / `reports/course_report.md` | 命令实跑、结论按实测 |

---

## Task 1: 段类型 —— 提交点覆盖三种模型

> **spec 裁定承接**：§4.2.1（**每个 kind 有它自己的 `doc_id` 空间**——Task 1 实施时撞出的裁定，
> 它推翻了本文档原先的隐含假设）。

> ## ⚠️ 本节下面的样例代码**有四处跑不起来**，照抄必踩坑（已实施完毕，见 `78efa95` 与 **G103**）
>
> 这一节是计划**动工前**写的，Step 1/Step 3 里的代码与真实 API 对不上。**实施时的实际做法**如下，
> 后面的 Task 若再碰到这些接口，一律以这一段为准：
>
> | 计划里写的 | 真实情况 |
> |---|---|
> | `d.commit(seal=True)` | **不可能实现**。段表从不存行数（行数由段文件大小算），目录因此算不出后继段的 `first_doc_id`，而校验要求同类型严格递增——这条 API **会被自己的校验拒掉**。真实入口是 `commit(refs)` |
> | `d.add_segment(kind=…, rows=…)` | 凭空的。未知 kind 的校验点在真实入口：`create(kinds=…)` / `SegmentRef(kind=…)` / `suffix_of()`，**同一处 `coerce`**，且 `null` 不当作"缺失" |
> | `directory.segments` | 不存在——段表对外是 `refs` |
> | `files_of(name)` | **只对向量段有意义**，非向量段当场报错；其它类型走新增的 `paths_of()` |
>
> **并且撞出一条计划完全没写的裁定**（G103 第 4 条，**后续 Task 必须遵守**）：
>
> > `create(kinds=("vector","row"))` 与线 3 的"doc_id 严格递增 / 只有末段 growing"**互相矛盾**。
> > 裁定：**每个 kind 有它自己的 doc_id 空间**，这两条规则**按 kind 各查一遍**。
> >
> > 单 kind 的段表（含 `data/` 里全部老库）行为与从前**一字不差**——149 条段相关既有用例全绿为证。
> >
> > 派生入口：`owner_of(doc_id, kind=)`、`growing_of(kind)`（`growing` 本身保持线 3 语义 = 向量段）、
> > `span_of(ref)` 按 `ref.kind` 找下一段；`SEGMENT_SUFFIXES` 改用 `segment_kind.all_suffixes()`，
> > 于是孤儿检测现在认得 `.rows / .edges / .out / .in / .btree`。
>
> **实施读数**：`1541 passed, 1 deselected`；向后兼容三条用例（手写无 `kind` 的 JSON、
> 真引擎建库后逐行删 `kind`、就地升级）全部通过；变异 **10/13 杀死**，唯一逃生者
> （`kind` 存枚举成员而非字符串）**已证明不可观测**。

**Files:** `src/sentidb/storage/segment_kind.py`（新）、`segments.py`（改）、`segment_store.py`（改）、`tests/test_segment_kind.py`（新）

**为什么先做这个**：spec §4.2——提交机制已经有了，缺的只是"段类型"。**这是整条线里唯一一处可以完全复用既有机制的地方**，先做它能把风险压到最低，也能立刻验证"一个提交点覆盖多种段"是不是真的成立。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_segment_kind.py
"""段类型：让一次 commit() 覆盖三种模型。

**这一条是整个方案的第一个赌注**：线 3 的段表与提交机制能不能不加语义改动地
承载"向量段 + 关系段 + 图段 + 索引段"？如果不能，架构地基就不成立（spec §12）。
所以第一条用例就要把它钉死，而不是等到后面才发现。
"""
import json
import pytest
from sentidb.storage.segments import SegmentDirectory
from sentidb.storage.segment_kind import SegmentKind, suffix_of, kinds_in


def test_every_kind_has_its_own_suffix_and_they_do_not_collide():
    """后缀不能撞——撞了的话 `orphan_files()` 会把一种段误认成另一种。"""
    suffixes = [suffix_of(k) for k in SegmentKind]
    assert len(set(suffixes)) == len(suffixes), f"后缀有重复：{suffixes}"


def test_a_manifest_can_hold_several_kinds_at_once(tmp_path):
    """**核心判据**：一个段表里同时有向量段与关系段，且都能被读回来。"""
    d = SegmentDirectory.create(tmp_path, first_doc_id=0, kinds=("vector", "row"))
    d.commit(seal=True)
    again = SegmentDirectory.load(tmp_path)
    assert kinds_in(again) == {"vector", "row"}


def test_an_unknown_kind_is_refused_by_name(tmp_path):
    """写进去一个没注册的 kind ⇒ 当场报中文错，不是静默当成向量段。"""
    d = SegmentDirectory.create(tmp_path, first_doc_id=0, kinds=("vector",))
    with pytest.raises(ValueError, match="没注册的段类型"):
        d.add_segment(kind="nosuchkind", name="seg-0001", rows=0)
```

Run: `python -m pytest -q tests/test_segment_kind.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.storage.segment_kind'`

- [ ] **Step 2: 实现 `segment_kind.py`**

```python
# src/sentidb/storage/segment_kind.py
"""段类型：一次提交覆盖多种数据模型。

## 为什么这是第一个 Task

spec §4 说得很直接：**提交机制已经有了**（线 3 的临时文件 + `os.replace` + 孤儿不可达，
而且是真进程 kill 演练出来的），缺的只有"段表知道这一段是什么"。

先做它有两个好处：
1. 它是**唯一一处可以完全复用既有机制**的地方，风险最低；
2. 它同时是**架构地基的试金石**——如果段表承载不了多种类型，spec §12 那个
   "停下来"的条件就触发了，越早知道越好。

## 为什么用注册表而不是字符串字面量

段类型的后缀会被 `orphan_files()` 用来判断"这个孤儿文件是什么"，
所以**后缀必须唯一**——两种类型撞了后缀，孤儿检测就会把一种段误认成另一种，
而那种错误只在崩溃恢复时才现形。用注册表 + 一条"后缀不重复"的用例把它挡住。
"""
from __future__ import annotations

from enum import Enum


class SegmentKind(str, Enum):
    VECTOR = "vector"     # 定长 dim×4 行 + .ids + .del
    ROW = "row"           # 变长行记录 + .del
    GRAPH = "graph"       # 定长边记录 + 双向 CSR + .del
    INDEX = "index"       # 持久化 B+ 树结点页


_SUFFIX: dict[SegmentKind, str] = {
    SegmentKind.VECTOR: ".seg",
    SegmentKind.ROW: ".rows",
    SegmentKind.GRAPH: ".edges",
    SegmentKind.INDEX: ".btree",
}

# 派生结构（封存时构建、与事实来源逐条相符，见 spec §6 的 I-MODEL）
_DERIVED: dict[SegmentKind, tuple[str, ...]] = {
    SegmentKind.VECTOR: (".ids",),
    SegmentKind.ROW: (),
    SegmentKind.GRAPH: (".out", ".in"),
    SegmentKind.INDEX: (),
}


def coerce(kind) -> SegmentKind:
    """把字符串或枚举统一成 `SegmentKind`，不认识的**当场报错**。

    `str` 混入让 `SegmentKind.VECTOR == "vector"` 成立，是为了让段表里的
    JSON（只能是字符串）读回来时不必到处 `SegmentKind(x)`；但写入口必须校验。
    """
    if isinstance(kind, SegmentKind):
        return kind
    try:
        return SegmentKind(kind)
    except ValueError:
        raise ValueError(
            f"没注册的段类型：{kind!r}；可用：{', '.join(k.value for k in SegmentKind)}"
        ) from None


def suffix_of(kind) -> str:
    return _SUFFIX[coerce(kind)]


def derived_suffixes(kind) -> tuple[str, ...]:
    return _DERIVED[coerce(kind)]


def kinds_in(directory) -> set[str]:
    """段表里实际出现了哪些类型（字符串形式，便于断言）。"""
    return {s.kind for s in directory.segments}
```

- [ ] **Step 3: 给 `SegmentDirectory` 加 `kind`**

读 `src/sentidb/storage/segments.py`，把 `_validate`、`create`、`add_segment`、`load`
与段引用（segment ref）的序列化处，各加一个 `kind` 字段：

- 段表 JSON 里每个段多一个 `"kind": "vector"`
- **缺 `kind` 的老段表按 `"vector"` 处理**（向后兼容——`data/` 里有线 3 建的库，必须还能打开）
- `add_segment(kind=...)` 走 `segment_kind.coerce()` 校验
- `files_of(name)` 按 kind 决定后缀

**必须有的兼容性用例**：手写一份**没有 `kind` 字段**的段表 JSON，`SegmentDirectory.load()`
必须成功且把这些段当作 `vector`。

- [ ] **Step 4: 运行测试**

Run: `python -m pytest -q tests/test_segment_kind.py tests/test_segment_store.py tests/test_migrate.py`
Expected: 新增用例通过 + 既有段相关用例**一条不红**

- [ ] **Step 5: 变异测量**

| 变异 | 该被哪条用例杀 |
|---|---|
| `suffix_of` 让两种 kind 返回同一后缀 | `test_every_kind_has_its_own_suffix_and_they_do_not_collide` |
| `coerce` 对未知 kind 返回 `VECTOR` | `test_an_unknown_kind_is_refused_by_name` |
| 段表序列化时不写 `kind` | `test_a_manifest_can_hold_several_kinds_at_once` |
| 老段表不按 vector 兜底 | 兼容性用例 |

- [ ] **Step 6: 提交**

```bash
git add src/sentidb/storage/segment_kind.py src/sentidb/storage/segments.py tests/test_segment_kind.py
git commit -m "feat(storage): 段表加 kind —— 一次 commit() 覆盖向量/关系/图/索引四种段"
```

---

## Task 2: 一套身份 —— `EntityKey`

> **spec 裁定承接**：§3.1（**身份来自源数据，我们不发明 id**）、§3.4（**派生边没有独立身份**，
> 是宿主实体投影的一部分；**只有源数据里独立存在的边才有独立身份**——目前只有 `follows`）、
> §3.5（**id 空间按 kind 声明**，一个 `(kind, id)` 只有一个身份）。

**Files:** `src/sentidb/identity.py`（新）、`tests/test_identity.py`（新）

**核心**（spec §3）：身份来自源数据，我们不发明 id。**`doc_id` 的含义从"进库序号"改成"这是哪个实体"。**

> ## ⚠️ 本节下面的样例代码**有三处是错的**（已实施完毕并**就地改正**，见 **G104**）
>
> 这一节同样是计划**动工前**写的。三处错都在"如何归一一个 id"上，而且**一处都不会报错**
> ——它们会静默给出两个身份。下面的两个代码块已经改成实施时的做法（完整正文见
> `src/sentidb/identity.py` 与 `tests/test_identity.py`，与这里逐字同源）：
>
> | 计划里写的 | 为什么错 | 真实做法 |
> |---|---|---|
> | `if isinstance(src_id, str) and src_id.isdigit(): … int(src_id)` | **按值的形状定 id 空间**。一个全数字的 32 位 hex 用户 id（`"0"*32` 是合法的 `CHAR(32)`）会被静默变成整数 `0`——同一个实体两个身份，两边都不报错 | id 空间**按 kind 声明**（源数据里 `users.user_id` 是 `CHAR(32)`、其余主键是 `BIGINT`）：数字型一律 `int`、hex 型一律 `str`，类型不对**当场报错** |
> | `__post_init__` 只校验"复合 kind 必须是元组" | **两个入口给出两个身份**：`EntityKey("answer","1000")` 与 `EntityKey("answer",1000)` 是两条不相等的键（hash 也不同），按主键查只命中其中一条 | `__post_init__` 与 `normalize()` 走**同一个归一函数**：身份是 `(kind, id)` 的函数，**与从哪个入口进来无关** |
> | 复合分支 `pair = tuple(src_id)` | 字符串是序列：`normalize("follow","ab")` 静默得到 `('a','b')`，**凭空造出一条边**；整数则抛 `TypeError` 而不是"当场报错" | 只接受**恰好两个元素的 `tuple`/`list`**（字符串/集合/字典/生成器一律拒——`{A,B} == {B,A}` 没有方向），两个端点各自再过一遍 user 的 id 空间 |
>
> 另有一条计划没写的裁定：**hex 原样保留，不转小写**。真数据里 3690 个 `user_id` 全是
> 小写（实测 `user_id GLOB '*[^0-9a-f]*'` 命中 0 条），所以这条在真数据上观测不到差别；
> 那就取更简单的那条，不引入一处看不见的加工。
>
> **实施读数**：`tests/test_identity.py` **19 条**；变异 **22/22 杀死**（另有 2 条反向
> canary 必须存活，实测确实存活）。`identity.py` 要到 Task 4/5/8/9 才接上主路径，所以
> 每个公开入口都有直接用例，另加一条把 Task 3/5/8 的用法**逐字复刻**的接口契约用例。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_identity.py   （完整 19 条见仓库；下面是骨架，判据逐字与仓库一致）
"""一套身份。**这是整个方案里唯一不可回避的改造**（spec §3.3）。"""
import pytest
from sentidb.identity import EntityKey, normalize

# 实测（data/relational.db，只取 id 与计数）：赞同数最高的那条回答
TOP_ANSWER_ID = 2077887321098265864
HEX_A = "c329b6c208d187555c62c232a40ecf15"       # 实测样例：32 位 hex 用户 id


def test_the_six_kinds_are_registered():
    assert {k.value for k in EntityKey.KIND} == {
        "user", "question", "answer", "article", "pin", "follow"}


def test_a_user_key_keeps_the_32_hex_id_verbatim():
    """用户的 id 是 32 位 hex——**不能当数字解析**，也不能有任何别的加工。"""
    k = EntityKey("user", HEX_A)
    assert k.src_id == HEX_A and type(k.src_id) is str
    mixed = "C329B6C208D187555C62C232A40ECF15"
    assert normalize("user", mixed).src_id == mixed          # 也不转小写


def test_an_answer_key_keeps_the_numeric_id_exactly():
    """回答的 id 是 19 位数字，**超出 float 精度**——经过浮点的加工会改掉它。

    第一句是牙齿：它证明这个夹具**能区分**"过没过浮点"。
    """
    assert int(float(TOP_ANSWER_ID)) != TOP_ANSWER_ID        # 实测差 8
    k = EntityKey("answer", TOP_ANSWER_ID)
    assert k.src_id == TOP_ANSWER_ID and type(k.src_id) is int
    assert str(k.src_id) == "2077887321098265864"
    assert normalize("answer", "2077887321098265864") == k   # 源数据那侧是数字串
    with pytest.raises(ValueError, match="BIGINT"):
        normalize("answer", float(TOP_ANSWER_ID))            # 过了浮点＝已经不是那个 id


def test_the_id_space_is_decided_by_the_kind_not_by_the_shape_of_the_value():
    """**这是计划原文的缺陷（G104）**：按 `str.isdigit()` 定 id 空间的话，全数字的
    32 位 hex 用户 id 会被静默变成整数——同一个实体两个身份。"""
    k = normalize("user", "0" * 32)
    assert k.src_id == "0" * 32 and type(k.src_id) is str
    assert type(normalize("answer", "1000").src_id) is int
    with pytest.raises(ValueError, match="CHAR\\(32\\)"):
        normalize("user", 1234)
    with pytest.raises(ValueError, match="True/False"):      # isinstance(True, int) 为真
        normalize("answer", True)


def test_a_follow_edge_key_is_a_normalized_pair_not_a_row_number():
    """**边的身份是复合键，不是行号**（spec §3.2）。"""
    a = normalize("follow", (HEX_A, "b" * 32))
    b = normalize("follow", [HEX_A, "b" * 32])               # JSON 回来是 list
    assert a == b and hash(a) == hash(b) and type(a.src_id) is tuple
    with pytest.raises(ValueError, match="复合键"):
        normalize("follow", 7)                               # **行号构造不出来**


def test_two_different_edges_are_not_equal():
    """反面：不同的边必须不等。**走 `normalize`**——计划原文直接构造，于是
    "归一化时把两个端点排序"那种变异它杀不掉（那处代码根本没被调用）。"""
    assert normalize("follow", ("a" * 32, "b" * 32)) != normalize("follow", ("b" * 32, "a" * 32))
    with pytest.raises(ValueError, match="复合键"):
        normalize("follow", "ab")            # `tuple("ab")` 会拆成 ('a','b')，凭空造出一条边


def test_normalize_refuses_a_kind_it_does_not_know():
    with pytest.raises(ValueError, match="没有这种实体"):
        normalize("nosuchkind", 1)
    with pytest.raises(ValueError, match="没有这种实体"):
        EntityKey("nosuchkind", 1)          # 另一个入口也要拒


def test_none_is_told_apart_from_a_wrong_type():
    """仓库规矩第 2 条：`is not None` **先于**类型校验。"""
    with pytest.raises(ValueError, match="不能是 None"):
        EntityKey("follow", None)


def test_the_same_identity_from_either_entry_point():
    """**这是"一套身份"的全部内容**（G104 第 2 条）。"""
    assert EntityKey("answer", "1000") == EntityKey("answer", 1000)
    assert len({EntityKey("answer", "1000"), EntityKey("answer", 1000),
                normalize("answer", "1000")}) == 1


def test_keys_are_ordered_so_they_can_be_sorted_without_a_key_function():
    """`dataclass(order=True)` 也是公开行为（`sorted(keys)` 不带 key 时走它）。

    **注意它与 `as_tuple()` 故意不同**：这里同 kind 内是数值序（9 < 10），树的键是字典序
    （"10" < "9"）——前者是 Python 对象的自然序，后者是 B+ 树要的全序，两个都要有。
    """
    assert [k.src_id for k in sorted([EntityKey("answer", 100), EntityKey("answer", 9),
                                      EntityKey("answer", 10)])] == [9, 10, 100]
    mixed = [EntityKey("user", HEX_A), EntityKey("follow", (HEX_A, "b" * 32)),
             EntityKey("answer", 1)]
    assert [k.kind for k in sorted(mixed)] == ["answer", "follow", "user"]   # 不 TypeError
```

Run: `python -m pytest -q tests/test_identity.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.identity'`

- [ ] **Step 2: 实现 `identity.py`**

```python
# src/sentidb/identity.py   （完整正文见仓库；下面是骨架，决定逐字与仓库一致）
"""一套身份：一个实体一个名字，名字来自源数据。

## 三条不能违反的

1. **id 原样保留，不做数值加工。** 回答 id 是 19 位数字（实测
   `2077887321098265864`），**超出 float 的精度**——`int(float(id))` 落回来差 8。
   用户的 id 是 32 位 hex，**不能当数字解析**。
2. **边的身份是复合键，不是行号。** 行号会随 compaction 重写而变，而身份必须跨重写稳定。
3. **不认识的 kind 当场报错**，不兜底——兜底会让"拼错类型"变成"静默查错实体"。

## G104：计划原文的三处缺陷就在下面这三处（已就地改正）

1. id 空间**按 kind 定**，不按值的形状定。2. `__post_init__` 与 `normalize` 走同一条
归一路径（身份是 `(kind, id)` 的函数）。3. 复合键只接受恰好两个元素的 tuple/list。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class _Kind(str, Enum):
    USER = "user"
    QUESTION = "question"
    ANSWER = "answer"
    ARTICLE = "article"
    PIN = "pin"
    FOLLOW = "follow"


def _available() -> str:
    return ", ".join(kind.value for kind in _Kind)


# id 空间**按 kind 声明**（源数据的关系模式：`users.user_id` 是 CHAR(32)、其余主键是
# BIGINT）。**不按值的形状推断**——`"0"*32` 是合法的 CHAR(32)，按形状定会让它变成 0。
# 漏声明一个 kind 的后果不是报错，而是"静默按 bigint 处理"——所以查注册表，查不到报错。
_ID_SPACE: dict[_Kind, str] = {
    _Kind.USER: "hex",              # CHAR(32)：32 位 hex 串，**原样保留**
    _Kind.QUESTION: "bigint",
    _Kind.ANSWER: "bigint",
    _Kind.ARTICLE: "bigint",
    _Kind.PIN: "bigint",
    _Kind.FOLLOW: "composite",      # (follower_id, followee_id)：两个 user_id
}

VECTORIZABLE = frozenset({_Kind.QUESTION, _Kind.ANSWER, _Kind.ARTICLE, _Kind.PIN})
HAS_ROW = frozenset({_Kind.USER, _Kind.QUESTION, _Kind.ANSWER, _Kind.ARTICLE, _Kind.PIN})


def _coerce_kind(kind) -> _Kind:
    """不认识的 kind **当场报错**；`None` 单独判（`is not None` 先于类型校验）。"""
    if isinstance(kind, _Kind):
        return kind
    if kind is None:
        raise ValueError(f"实体类型不能是 None；可用：{_available()}")
    try:
        return _Kind(kind)
    except ValueError:
        raise ValueError(f"没有这种实体：{kind!r}；可用：{_available()}") from None


def _space_of(resolved: _Kind) -> str:
    """这个 kind 的 id 空间。**注册表里没有它 ⇒ 当场报错**，不兜底成数字型。"""
    try:
        return _ID_SPACE[resolved]
    except KeyError:
        raise ValueError(f"{resolved.value} 没有声明 id 空间；"
                         f"已声明：{', '.join(k.value for k in _ID_SPACE)}") from None


def _coerce_src_id(resolved: _Kind, src_id, *, where: str):
    """数字型 kind → int；hex 型 → str（原样，含大小写）；复合 → 恰好两个元素的 tuple。

    **两个入口（`normalize()` 与 `EntityKey(...)`）共用这一个函数**。
    """
    if src_id is None:
        raise ValueError(f"{where} 不能是 None（None 不是一个 id）")
    space = _space_of(resolved)

    if space == "composite":
        # 只认 tuple/list：字符串是序列（`tuple("ab")` → ('a','b')，凭空造出一条边），
        # 集合没有方向（`{A,B} == {B,A}`，而 (A→B) 与 (B→A) 是两条边）。
        if not isinstance(src_id, (tuple, list)):
            raise ValueError(f"{where} 是复合键，必须是恰好两个元素的 tuple/list，"
                             f"收到 {type(src_id).__name__}：{src_id!r}")
        if len(src_id) != 2:
            raise ValueError(f"{where} 必须是二元组（follower_id, followee_id），"
                             f"收到 {len(src_id)} 个元素：{src_id!r}")
        return (_coerce_src_id(_Kind.USER, src_id[0], where=f"{where} 的第一个元素"),
                _coerce_src_id(_Kind.USER, src_id[1], where=f"{where} 的第二个元素"))

    if space == "hex":
        if not isinstance(src_id, str):
            raise ValueError(f"{where} 在源数据里是 CHAR(32) 的 hex 串，只能是 str，"
                             f"收到 {type(src_id).__name__}：{src_id!r}")
        if not src_id:
            raise ValueError(f"{where} 不能是空串（源数据里没有这一行）")
        return src_id

    if space != "bigint":           # 注册表里写了个不认识的空间名，同样不许兜底
        raise ValueError(f"{where} 的 id 空间 {space!r} 不认识（只认 "
                         f"hex / bigint / composite）")

    # 数字型 kind：源数据里是 BIGINT。**只接受 int 与纯数字串。**
    if isinstance(src_id, bool):
        raise ValueError(f"{where} 不能是 True/False（它不是一个 id）")
    if isinstance(src_id, int):
        return src_id
    if isinstance(src_id, str) and src_id.isascii() and src_id.isdigit():
        return int(src_id)
    # 这里**不写 `try: int(src_id)`**：`int()` 会笑纳 "1_000" / "+1000" / " 1000" /
    # 全角 "１２３"，它们都不是源数据里的 id；`float` 更要挡在门外（19 位数字超出精度）。
    raise ValueError(f"{where} 在源数据里是 BIGINT，只能是 int 或纯数字串，"
                     f"收到 {type(src_id).__name__}：{src_id!r}")


@dataclass(frozen=True, order=True)
class EntityKey:
    """一个实体的名字。**不可变、可哈希、可排序**（要当 B+ 树的键）。"""

    kind: str
    src_id: object          # 单值 kind 是 int/str；复合 kind 是 tuple[str, str]

    KIND = _Kind

    def __post_init__(self) -> None:
        # **归一，不只是校验**：只校验的写法会让 `EntityKey("answer","1000")` 与
        # `EntityKey("answer",1000)` 成为两个键（G104 第 2 条）。
        resolved = _coerce_kind(self.kind)
        object.__setattr__(self, "kind", resolved.value)      # 存字符串：盘上是什么就存什么
        object.__setattr__(self, "src_id", _coerce_src_id(
            resolved, self.src_id, where=f"{resolved.value} 的 src_id"))

    @property
    def is_composite(self) -> bool:
        """这个 kind 的身份是不是复合键（目前只有 `follow`）。**只查注册表**。"""
        return _ID_SPACE.get(_Kind(self.kind)) == "composite"

    @property
    def has_vector(self) -> bool:
        return _Kind(self.kind) in VECTORIZABLE

    @property
    def has_row(self) -> bool:
        return _Kind(self.kind) in HAS_ROW

    def as_tuple(self) -> tuple[str, str]:
        """给 B+ 树当键用的**全序**形式：先比 kind 字符串，再比 id 的字符串形式。

        **为什么不直接用 `dataclass(order=True)` 那个自然序**：树的键要真的落进结点页
        （Task 3："键是短字符串元组"），而范围查询的端点是由 `str(值)` 拼的（Task 5 的
        `_sort_key`）——两处必须是**同一个序**，否则端点落在树的另一边，表现为"范围查询
        少几行"而不报错。代价是数字 id 按**字典序**而非数值序（`"10" < "100" < "9"`）。
        """
        return (self.kind, str(self.src_id))


def normalize(kind, src_id) -> EntityKey:
    """写入口。它和直接构造 `EntityKey(...)` **走同一条归一路径**——两者对同一个
    `(kind, id)` 给出的键一定相等，这不是巧合，是判据。"""
    return EntityKey(_coerce_kind(kind).value, src_id)
```

- [ ] **Step 3: 运行测试**

Run: `python -m pytest -q tests/test_identity.py`
Expected: `19 passed`（计划原文写的是 6 条；实施时按"每条判据都要能区分对错"补到 19 条）

- [ ] **Step 4: 变异测量**

| 变异 | 该被哪条用例杀 |
|---|---|
| 用 `float(src_id)` 归一 | `test_an_answer_key_keeps_the_numeric_id_exactly`（它第一句先量 `int(float(id)) != id`） |
| 边的身份改成行号（复合键退化成计数） | `test_a_follow_edge_key_is_a_normalized_pair_not_a_row_number`（整数端点构造不出来） |
| 复合键排序前先 `set()`/`sorted()`（丢掉方向） | `test_two_different_edges_are_not_equal`——**必须让它走 `normalize`**，直接构造 `EntityKey` 的话那处代码根本没被调用 |
| 未知 kind 兜底成 `answer` | `test_normalize_refuses_a_kind_it_does_not_know` |
| id 空间按值的形状定（计划原文的写法） | `test_the_id_space_is_decided_by_the_kind_not_by_the_shape_of_the_value` |
| 注册表漏声明/写错空间名 ⇒ 兜底成数字型 | `test_a_kind_the_registry_does_not_cover_is_refused_not_defaulted` |
| `__post_init__` 只校验不归一 | `test_the_same_identity_from_either_entry_point` |

实测：**22/22 杀死**（脚本 `scripts/mutation_line5_task2_identity.py`，另带 2 条反向
canary，它们必须存活——实测确实存活，且按规矩跑了全量：`1560 passed, 1 deselected`；
每条变异先用 `inspect.getsource` + `sentidb.__file__` 证明**真的被加载**）。

> **反向 canary 被"假杀"过两次，两次都不是变异体干的——全量复核不能直接当判据**：
>
> 1. **两个 pytest 同时跑时的撞车**：`tests/test_doc_references.py` 的金丝雀原先用**固定
>    文件名**写在 `src/sentidb/` 下，而本脚本会跑全量 pytest——另一边（主控）也在跑。于是
>    一方的检查器看到另一方**正在用**的那个文件，报出"悬空 1 处"，R02 就被判成了 DEAD。
>    **这不是本 Task 的代码问题**（单独应用 R02、只跑那两条检查器用例是绿的），主控已把
>    金丝雀改成带 PID 的名字（`4a9057d`）。
> 2. **我自己写的一个假路径例子**：脚本 docstring 里那句"`FAILED …`"样式的字面量被检查器
>    当成了一处悬空引用——判据本身也在被检查。
>
> 所以脚本对"目标用例没杀"的变异体加了一步**还原后基线复核**：全量里的红用例先还原再跑
> 一遍，还原后还红（或与本次变异无关）的不算这个变异杀的。Task 1 的脚本是硬编码一个
> "已知红"文件名，这里改成量出来的，不靠名单。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/identity.py tests/test_identity.py
git commit -m "feat(identity): 一套身份 —— EntityKey 取自源数据，边是复合键不是行号"
```

---

## Task 3: 持久化 B+ 树 —— 还掉线 4 那笔欠账

**Files:** `src/sentidb/index/btree_file.py`（新）、`tests/test_btree_file.py`（新）

**这就是线 4 计划里承诺过、但从未创建的 `btree_file.py`**（当时的 docstring 说"已在计划末尾列为后续项"，而计划末尾并没有列它——那处偏离后来是被 `scripts/check_doc_references.py` 扫出来的）。**现在它有了真实调用方**：关系模型的主键索引与二级索引。没有它，"自研索引"永远只是个对照实验里的展品。

> ## ⚠️ 本节下面的样例代码**有六处跑不起来**（已实施完毕并**就地改正**，见 **G105**）
>
> 这一节是计划**动工前**写的，代码块现在已经是**仓库里那份**（逐字同源）。把原稿那段实现
> 原样抽出来跑它自己的 7 条用例，实测 **6 failed / 1 passed**——那 6 条根本走不到断言上：
> 第 4 次插入之后再读就当场 `TypeError`。另外三处是**落盘这一层必须有、原稿没有**的东西
> （缩根、孤儿页不计漏、`_rebalance` 的占用率读数）。**后面的 Task 若再碰到这些接口，
> 一律以本节为准**：
>
> | 计划原文写的 | 为什么错 | 真实做法 |
> |---|---|---|
> | `keys n × [u16 长度][utf-8 字节]`，`_encode_keys` 对非字符串键做 `str(k)` | 键是**字符串元组**（`EntityKey.as_tuple()` 的产物）。`str(("answer","1"))` 落盘是 `('answer', '1')`，读回来是**字符串**；重开后 `get(元组)` 拿元组去 `bisect` 一串字符串，当场 `TypeError` | 键按 **JSON 数组**编码、解码回**元组**（与 Python 的元组序一致） |
> | `leaf n × [u64 value]`（值数 = 键数），配一个 `_regroup()` 声称"一页里同一个 key 只会出现一次" | **这句话在重复值面前是假的**，而重复值是常态（`voteup_count = 0` 实测 368 条）：一个键挂 20 个值时，读回来变成 20 个"只有一个值的键"（把键编码单独修好之后**仍然红**：`assert [0] == [0, 1, …, 19]`） | 每页带一个**逐键值数** `counts`（n × u16），读回时按它分组；`n_vals != sum(counts)` 当场报错 |
> | `_put` 里"先 `_write_page(page)`、再判断要不要分裂" | `order+1` 个键的**超载页会真的落盘**：键长一点就撞上"页面溢出"，而这一页本来马上就要被拆掉 | **先改内存里的结点、超了就分裂**（两半各写一次），否则写这一页——超载的页一个字节都不落盘 |
> | `delete()` 里 `page.values[i].remove(value)` | 键在、值不在时 `list.remove` 抛 `ValueError`，而 `delete()` 声称返回 bool——删一条不存在的数据是索引重建/重复导入的常态 | `value not in page.values[i]` ⇒ 如实 `return False` |
> | `_find` 里的 `value_ok(page, i)` 与那个三元表达式 | **废话**（`_find` 只需要判断"键在不在"，值在不在由 `delete` 自己判）。计划原文已注明它是**故意的反面样本** | 删掉，只留 `return (i < len(page.keys) and page.keys[i] == key), path` |
> | `exists = … and getsize >= 头大小`；`if create or not exists: open(w+b)` | 一个被**截到不足 32 字节**的索引文件走了"新建"那条路：不报错，还**把剩下的字节抹掉**；而 `create=False` 遇到不存在的文件会静默建一棵空树（拼错的索引路径表现成"索引里就是没有这条数据"） | 不存在 ⇒ `FileNotFoundError`；存在但读不出头、或长度与页数不自洽 ⇒ 报错 |
>
> 还有两处**计划没写、但必须有的裁定**：**缩根**（根只剩一个孩子要降层、根空了把根页号
> 归 0，否则"空树 = 页号 0"这条约定会破）与**孤儿页不回收但页数照算**（合并留下的页
> 不再可达，交给 compaction；页数照算，否则"页数 vs 文件长度"的自洽校验会在重开时把
> 一棵好树判成半截的）。

- [ ] **Step 1: 写失败测试**

```python
"""持久化 B+ 树。

算法照搬 `btree.py`（已被 fuzz 过），**本模块只加一件事：结点住在页里**。
所以这里每一条用例都要盯**落盘特有**的错法——那些在内存版里根本不会发生。

**一条最容易写错、而且功能测试抓不到的**：分裂之后只写回叶子、忘了写回父结点。
只读当前进程的话一切正常（页缓存里那棵树是好的），**重开就断**。所以凡是要抓这类错的
用例，都必须在用例里**真的重开一次**。

计划原文（Task 3 Step 1）给的用例有两处不够，已就地改正并记在计划的 G105 里，
两处都写在对应那条用例的 docstring 里：

1. `test_a_split_writes_the_parent_back` 原文只插 6 个键，而那是**根**叶子的分裂
   ——新根由 `put()` 自己显式写出，那句"写回父结点"根本没被执行到，**杀不掉那个变异体**；
2. 原文没有一条用例盯 `_rebalance` 的**叶子键数下界**，而"删除不做再平衡"这个变异体
   功能上完全正确，只能靠占用率来测（线 4 的 G7 就是在这里栽过的）。
"""
import json

import pytest

from sentidb.index.btree import BPlusTree
from sentidb.index.btree_file import BTreeFile, PAGE_SIZE


def test_put_get_roundtrip(tmp_path):
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "3"), 33)
    t.put(("answer", "1"), 11)
    assert t.get(("answer", "3")) == [33]
    assert t.get(("answer", "2")) == []
    assert t.get(("answer", "1")) == [11]
    t.close()


def test_an_empty_tree_answers_empty_and_starts_at_page_zero(tmp_path):
    """空树这一条路（`root_page_id == 0`）**每一条读入口都要走一遍**。

    页号从 1 开始、0 表示"没有"，所以空树是"根页号 = 0"，而不是"根页号指向一个空页"。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    assert t.root_page_id == 0
    assert t.get(("answer", "1")) == []
    assert t.range(("answer", "0"), ("answer", "9")) == []
    assert t.delete(("answer", "1"), 1) is False
    assert t.leaf_key_counts() == []
    assert t.stats() == {"order": 4, "height": 0, "nodes": 0, "entries": 0,
                         "leaves": 0, "leaf_keys_min": 0, "leaf_keys_max": 0,
                         "npages": 0}
    t.close()
    again = BTreeFile(p, order=4)                 # 空树也要能重开
    assert again.root_page_id == 0 and again.get(("answer", "1")) == []
    again.close()


def test_everything_survives_close_and_reopen(tmp_path):
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for i in range(200):
        t.put(("answer", str(i)), i * 7)
    t.fsync()
    before = t.range(("answer", "10"), ("answer", "20"))
    t.close()

    again = BTreeFile(p, order=4)
    assert again.range(("answer", "10"), ("answer", "20")) == before
    for i in range(200):
        assert again.get(("answer", str(i))) == [i * 7], f"键 {i} 重开后丢了"
    assert before, "范围查询本身是空的：这条用例就没在测东西"
    again.close()


def test_a_split_writes_the_parent_back(tmp_path):
    """**分裂后父结点必须落盘。**

    只写叶子的实现：本进程内 `get` 全对（页缓存里那棵树是好的），
    **重开就查不到**——而"重开"这件事必须在用例里真的做一次。

    **计划原文这里插 6 个键，不够**：order=4 时 6 个键确实触发了叶子分裂，
    但那是**根**叶子的分裂，新根是 `put()` 自己显式写出去的，`_put()` 里那句
    "把父结点写回"根本没被执行到——变异体照样绿。要让它被执行，得让**非根**叶子分裂，
    也就是树高 ≥ 3。所以这里插 60 个键，并**先断言树真的长到了 3 层**：
    这条断言是夹具的牙齿，它证明这个场景真的搭出来了（不然用例可能在空转）。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(60):
        t.put(("answer", str(k)), k)
    assert t.stats()["height"] >= 3, (
        f"夹具没搭出来：树高只有 {t.stats()['height']}，没有非根叶子分裂过，"
        f"这条用例就杀不掉'忘写父结点'")
    t.fsync()
    t.close()
    again = BTreeFile(p, order=4)
    for k in range(60):
        assert again.get(("answer", str(k))) == [k], f"分裂后键 {k} 没写回父结点"
    again.close()


def test_a_root_split_changes_the_root_page_id_in_the_header(tmp_path):
    """根分裂后**文件头里的根结点编号真的变了**——否则重开会从旧根开始走。"""
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    t.put(("answer", "0"), 0)
    root_before = t.root_page_id
    for k in range(1, 60):
        t.put(("answer", str(k)), k)
    assert t.root_page_id != root_before, "根分裂了但根编号没变"
    t.fsync()
    t.close()
    again = BTreeFile(p, order=4)
    assert again.root_page_id == t.root_page_id
    again.close()


def test_the_header_is_written_the_moment_the_root_splits(tmp_path):
    """根分裂那一下**必须当场**把新根页号写进文件头。

    为什么不能只靠上面那一条：`_alloc()` 每次分配页都会写一次文件头，而它用的
    `root_page_id` 是内存里那个**已经更新过**的值——所以只要根分裂之后还有任何一次
    页分配，那个漏掉的文件头就会**被顺手补上**，变异体于是活下来（实测 B02 逃过一次）。

    夹具：插到**恰好**发生根分裂为止（order=4 时第 5 个键），之后不再插入、不再分配页，
    立刻 fsync + close。变异体下重开时文件头里的根还是**旧的那个叶子**，右半边整片查不到。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(5):                     # order=4：第 5 个键撑爆根叶子 ⇒ 根分裂
        t.put(("answer", str(k)), k)
    assert t.stats()["height"] == 2, "夹具没搭出来：这一次插入没有让根分裂"
    root_after_split = t.root_page_id
    t.fsync()
    t.close()
    again = BTreeFile(p, order=4)
    assert again.root_page_id == root_after_split, "根分裂那一下没把根页号写进文件头"
    for k in range(5):
        assert again.get(("answer", str(k))) == [k]
    again.close()


def test_a_truncated_page_file_is_refused_not_half_read(tmp_path):
    """写了一半的页文件 ⇒ 打开时**报中文错**，不是读到半棵树。

    截断到"文件头 + 若干页 + 半页"：任何诚实的实现都应当发现最后那一页不完整。
    这里能查出来靠的是**文件头里的页数必须与文件长度自洽**。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(50):
        t.put(("answer", str(k)), k)
    t.fsync()
    t.close()
    raw = p.read_bytes()
    p.write_bytes(raw[: len(raw) - PAGE_SIZE // 2])
    with pytest.raises(ValueError, match="页"):
        BTreeFile(p, order=4)


def test_a_file_shorter_than_the_header_is_never_silently_rebuilt(tmp_path):
    """截到连文件头都不够 ⇒ 报错，**不是**"当作新文件建一棵空树"。

    计划原文的 `__init__` 判据是 `create or not exists`，而 `exists` 写的是
    "文件存在且长度 ≥ 文件头"——于是一个被截到 16 字节的索引文件走了"新建"那条路：
    **不报错，还把剩下的字节抹掉**。那正是这一条要挡的"半棵树"。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    t.put(("answer", "1"), 1)
    t.close()
    raw = p.read_bytes()[:16]
    p.write_bytes(raw)
    with pytest.raises(ValueError, match="文件头"):
        BTreeFile(p, order=4)
    assert p.read_bytes() == raw, "报错归报错，不许把原文件改掉"


def test_a_missing_file_is_not_silently_created(tmp_path):
    """打开一个**不存在**的索引文件要报错：静默建一棵空树会让"拼错的路径"
    表现成"索引里就是没有这条数据"。建库要显式 `create=True`。"""
    with pytest.raises(FileNotFoundError, match="不存在"):
        BTreeFile(tmp_path / "nope.btree", order=4)


def test_a_file_that_is_not_a_tree_is_refused(tmp_path):
    p = tmp_path / "x.btree"
    p.write_bytes(b"not-a-btree" + b"\x00" * 64)
    with pytest.raises(ValueError, match="魔数"):
        BTreeFile(p, order=4)


def test_opening_with_another_order_is_refused(tmp_path):
    """B+ 树的形状依赖 order：换一个 order 打开必须当场拒绝，不许"照旧读"。"""
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    t.put(("answer", "1"), 1)
    t.close()
    with pytest.raises(ValueError, match="order=4"):
        BTreeFile(p, order=8)


@pytest.mark.parametrize("bad_order", [0, 2, True, 1 << 33])
def test_the_order_is_validated(tmp_path, bad_order):
    with pytest.raises(ValueError, match="order"):
        BTreeFile(tmp_path / "i.btree", order=bad_order, create=True)


def test_a_key_must_be_a_non_empty_string_tuple(tmp_path):
    """键就是 `EntityKey.as_tuple()` 的产物：短字符串元组。

    **两个入口都要拦**：写入口（`put`/`delete`）与读入口（`get`/`range`）。
    `list` 收下（JSON 回来就是 list，那与元组是同一个键）。`None` 单独说
    （仓库规矩第 2 条：`is not None` 先于类型校验）。
    """
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "1"), 11)
    assert t.get(("answer", "1")) == [11]
    assert t.get(["answer", "1"]) == [11], "JSON 回来的 list 与原元组必须是同一个键"
    assert t.range(["answer", "0"], ["answer", "9"]) == [(("answer", "1"), 11)]
    # `is not None` 先于类型校验（仓库规矩第 2 条）：None 有它自己那句话
    with pytest.raises(ValueError, match="不能是 None"):
        t.put(None, 1)
    with pytest.raises(ValueError, match="不能是 None"):
        t.get(None)
    for bad in ("answer", (), ("answer", 1), (1, 2), None, {("answer", "1")}):
        with pytest.raises(ValueError, match="键"):
            t.put(bad, 1)
        with pytest.raises(ValueError, match="键"):
            t.get(bad)
        with pytest.raises(ValueError, match="键"):
            t.range(bad, ("answer", "9"))
        with pytest.raises(ValueError, match="键"):
            t.delete(bad, 11)
    assert t.get(("answer", "1")) == [11], "上面那些拒绝都不许改动树"
    t.close()


@pytest.mark.parametrize("bad_value", ["11", 1.5, None, True, -1, 1 << 64])
def test_a_value_must_be_a_u64_integer(tmp_path, bad_value):
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    with pytest.raises(ValueError, match="整数|u64"):
        t.put(("answer", "1"), bad_value)
    t.close()


def test_get_hands_out_a_copy_not_the_page(tmp_path):
    """`get` 返回副本：调用方 `pop`/`append` 那个列表**不许改到树里的结构**。"""
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "1"), 11)
    t.put(("answer", "1"), 12)
    hits = t.get(("answer", "1"))
    hits.append(999)
    hits.pop(0)
    assert t.get(("answer", "1")) == [11, 12]
    t.close()


def test_a_page_that_is_corrupt_is_refused_with_its_page_number(tmp_path):
    """页**里面**的坏法在读到那一页时报中文错，并指出页号。

    与截断那一条分工不同：文件头与页数自洽在**打开时**校验，页内容的坏法只能读到
    那一页时才发现。四种坏法各修一个字节——**它们是四种不同的成因**
    （写错类型、页头计数失控、逐键计数与值总数不符、键长越界），
    所以四条都要真的验一遍，不能只测一条就以为"坏页会报错"。

    页 1 的布局（`PAGE_SIZE=4096`，文件头 32 字节；见模块 docstring 的页面格式）：
    32 = kind，33 = n（u32），45 = n_vals（u32），49 = 第一个键的 u16 长度前缀，
    65 = 逐键计数（第一个键的 u16）。
    """
    key = ("answer", "0")
    key_len = len(json.dumps(list(key), separators=(",", ":")))
    assert 65 == 32 + 17 + 2 + key_len, "测试自己记的偏移与页面格式对不上了"

    def corrupt(offset, blob):
        path = tmp_path / f"corrupt-{offset}-{blob.hex()}.btree"
        t = BTreeFile(path, order=4, create=True)
        t.put(key, 5)
        t.close()
        raw = bytearray(path.read_bytes())
        raw[offset:offset + len(blob)] = blob
        path.write_bytes(bytes(raw))
        again = BTreeFile(path, order=4)
        with pytest.raises(ValueError, match="页 1"):
            again.get(key)
        again.close()

    corrupt(32, b"\x07")                     # kind 字段不认识
    corrupt(33, (200).to_bytes(4, "little"))  # n 超过 order
    corrupt(45, (99).to_bytes(4, "little"))   # 值总数与逐键计数不符
    corrupt(49, (0xFFFF).to_bytes(2, "little"))   # 键长越过了页边界

    # 第五种：**内部结点**那一页不该有值（上面四条改的都是叶子）。页号从文件头里读，
    # 并先断言那一页真的是内部结点——否则这条用例可能在对着一片叶子空跑。
    path = tmp_path / "corrupt-internal.btree"
    t = BTreeFile(path, order=4, create=True)
    for k in range(60):
        t.put(("answer", str(k)), k)
    t.close()
    raw = bytearray(path.read_bytes())
    root = int.from_bytes(raw[12:20], "little")
    first = 32 + (root - 1) * PAGE_SIZE
    assert raw[first] == 1, "夹具没搭出来：根那一页不是内部结点"
    raw[first + 13:first + 17] = (5).to_bytes(4, "little")
    path.write_bytes(bytes(raw))
    again = BTreeFile(path, order=4)
    with pytest.raises(ValueError, match=f"页 {root}"):
        again.get(("answer", "0"))
    again.close()

    # 第六种：**页头说它有 5 个键，而 order=4**。这一页是**手工拼的**（用模块自己的
    # 编码函数），因为要让它"除了键数以外全都自洽"：5 个键、5 个逐键计数、5 个值都对得上。
    # 不这么拼的话，去掉"键数 ≤ order"那条校验之后，坏页仍然会撞上解码器的报错
    # （报错也带页号），这个变异体就成了观测不到的等价变异——实测它逃过一次。
    from sentidb.index import btree_file as fmt
    path = tmp_path / "corrupt-overorder.btree"
    t = BTreeFile(path, order=4, create=True)
    t.put(("answer", "0"), 0)
    t.close()
    keys = [("answer", str(i)) for i in range(5)]          # 5 > order=4
    body = (fmt._encode_keys(keys)
            + b"".join(fmt._U16.pack(1) for _ in keys)
            + b"".join(fmt._U64.pack(i) for i in range(5)))
    page = fmt._PAGE_HEAD.pack(fmt.LEAF, len(keys), 0, len(keys)) + body
    raw = bytearray(path.read_bytes())
    raw[32:32 + PAGE_SIZE] = page + b"\x00" * (PAGE_SIZE - len(page))
    path.write_bytes(bytes(raw))
    again = BTreeFile(path, order=4)
    with pytest.raises(ValueError, match="页 1"):
        again.get(("answer", "0"))
    again.close()


def test_a_page_that_cannot_fit_is_refused_instead_of_growing_the_order(tmp_path):
    """一页装不下 ⇒ 当场报错，**不静默加大 order**（也不静默多写几个字节）。

    `order` 与键长一起决定一页能装多少：order=64 配 200 字节的键，一页装不下 65 个。
    静默"多写几字节"会让**后面每一页的偏移整体错位**——那种错在下次打开时才现形，
    而那时的症状是"页数与文件头不符"，完全指不到"键太长"。
    """
    t = BTreeFile(tmp_path / "i.btree", order=64, create=True)
    with pytest.raises(ValueError, match="溢出"):
        for i in range(80):
            t.put(("answer", "x" * 200 + str(i)), i)
    t.close()


def test_it_agrees_with_the_in_memory_tree(tmp_path):
    """**独立真值**：内存版 `BPlusTree` 已经被 fuzz 过，拿它当对照。

    随机抽 100 个键 + 一段区间，两棵树的答案必须逐条相同。
    **不比"两条路都对同一个错"**——内存版是独立的实现，不是本模块的另一种调法。
    """
    import random
    rng = random.Random(20260929)
    pairs = [(("answer", str(i)), i) for i in range(300)]
    rng.shuffle(pairs)

    mem = BPlusTree(order=8)
    disk = BTreeFile(tmp_path / "i.btree", order=8, create=True)
    for k, v in pairs:
        mem.insert(k, v)
        disk.put(k, v)
    disk.fsync()

    for _ in range(100):
        k = ("answer", str(rng.randrange(300)))
        assert disk.get(k) == mem.search(k), f"键 {k} 两棵树不一致"
    # **端点不能反**：`as_tuple()` 用的是**字典序**，`"50" > "150"`（'5' > '1'），
    # 所以计划原文那一对端点把 `[low, high)` 变成了**空区间**——那条断言于是退化成
    # "两个空列表相等"，连"`range` 恒返回空"的实现都照样绿（实测 B28 变异体在计划那条
    # 用例下 PASSED）。这里换一对真的有序的端点，并先断言结果不是空的。
    lo, hi = ("answer", "10"), ("answer", "20")
    hits = disk.range(lo, hi)
    assert len(hits) >= 10, f"这条断言在空转：区间里只有 {len(hits)} 条"
    assert hits == mem.range(lo, hi)
    disk.close()


def test_every_key_and_every_leaf_agrees_with_the_memory_tree(tmp_path):
    """抽样那一条有运气成分：**中位键被移动/丢掉**这种错只打中分裂点上的那几个键，
    100 抽 300 未必每轮都抽得中。这里把全部 300 个键逐条比一遍，
    再比一次**全量范围扫描**（那会走过每一片叶子，等于逐页对拍），
    最后在**两边同时删掉三分之一**之后重比一遍——借位/合并只在删除时走。
    """
    import random
    rng = random.Random(20260930)
    pairs = [(("answer", str(i)), i * 3) for i in range(300)]
    rng.shuffle(pairs)

    mem = BPlusTree(order=8)
    disk = BTreeFile(tmp_path / "i.btree", order=8, create=True)
    for k, v in pairs:
        mem.insert(k, v)
        disk.put(k, v)
    disk.fsync()

    for k, v in pairs:
        assert disk.get(k) == mem.search(k) == [v], f"键 {k} 两棵树不一致"
    lo, hi = ("answer", ""), ("answer", "z")
    assert disk.range(lo, hi) == mem.range(lo, hi)
    assert len(disk.range(lo, hi)) == 300

    for i in range(0, 300, 3):
        assert (disk.delete(("answer", str(i)), i * 3)
                == mem.delete(("answer", str(i)), i * 3) is True)
    for k, v in pairs:
        assert disk.get(k) == mem.search(k), f"删过之后键 {k} 两棵树不一致"
    disk.fsync()
    disk.close()
    again = BTreeFile(tmp_path / "i.btree", order=8)
    assert again.range(lo, hi) == mem.range(lo, hi), "删除后的全量扫描与内存版不一致"
    again.close()


def test_duplicate_values_and_delete_survive_a_reopen(tmp_path):
    """重复值 + 删除后重开——借位/合并的分支只在删除时走，重开才验得到。

    **重复值是常态**（实测 `voteup_count = 0` 有 368 条），所以"一个键挂 20 个值"
    这件事必须逐条读回来：页里只写了一个值数而没有逐键计数的话，
    这 20 个值会被读成 20 个"只有一个值的键"（计划原文的 `_regroup()` 就是这么写的）。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for v in range(20):
        t.put(("answer", "0"), v)          # 同一个键 20 个值
    for k in range(1, 100):
        t.put(("answer", str(k)), k)
    assert t.get(("answer", "0")) == list(range(20))
    for k in range(1, 90):
        assert t.delete(("answer", str(k)), k) is True
    t.fsync()
    t.close()

    again = BTreeFile(p, order=4)
    assert sorted(again.get(("answer", "0"))) == list(range(20))
    for k in range(90, 100):
        assert again.get(("answer", str(k))) == [k]
    again.close()


def test_deleting_does_not_degrade_the_tree(tmp_path):
    """**判据是叶子的键数下界，不是树高**（线 4 的 G7）。

    "删除不做再平衡"在功能上完全正确——路标只是下界，删掉一个键只会让下界变松，
    不会让搜索走错子树。所以它**杀不死任何"哪边对"的用例**：只能看占用率。
    线 4 栽过一次：当时断言的是**树高**，而结构一动不动时树高恰好不变，
    那条断言在变异体下照样绿。这一轮换成 `order=4 ⇒ 非根叶子至少 2 个键`
    （B+ 树的下界是 ⌈(order+1)/2⌉-1 = 2，**这个 2 是从 order 推的，不是抄实现的内部常量**）。

    删一半（隔一个删一个），叶子数还很多，所以下界断言不空转。
    """
    p = tmp_path / "i.btree"
    t = BTreeFile(p, order=4, create=True)
    for k in range(200):
        t.put(("answer", str(k)), k)
    pages_full = t.stats()["npages"]
    for k in range(0, 200, 2):
        assert t.delete(("answer", str(k)), k) is True
    counts = t.leaf_key_counts()
    assert len(counts) >= 2, f"夹具没搭出来：只剩 {len(counts)} 片叶子，下界断言就空转了"
    assert min(counts) >= 2, f"有叶子欠载（不做再平衡的征兆）：{sorted(counts)}"
    assert t.stats()["leaf_keys_min"] >= 2
    # 页号只增不减（合并留下的孤儿页不回收，交给 compaction），
    # 但**页数照算**——否则文件长度的自洽校验会在重开时把一棵好树判成半截的
    assert t.stats()["npages"] == pages_full
    t.fsync()
    t.close()
    assert p.stat().st_size == 32 + pages_full * PAGE_SIZE
    again = BTreeFile(p, order=4)
    assert min(again.leaf_key_counts()) >= 2, "再平衡后的形状没落盘"
    for k in range(0, 200, 2):
        assert again.get(("answer", str(k))) == []
    for k in range(1, 200, 2):
        assert again.get(("answer", str(k))) == [k]
    again.close()


def test_deleting_a_value_that_is_not_there_returns_false(tmp_path):
    """**`delete` 声称返回 bool，就得真的能返回 False。**

    计划原文写的是 `page.values[i].remove(value)`：键在、值不在时它抛 `ValueError`
    （`list.remove` 的行为），于是"删一条不存在的数据"这条路在索引层是崩的——
    而它恰恰是索引重建、重复导入这类批量路径的常态。

    顺带钉住空树那条路：删掉最后一个键之后根页号回到 0（"空树"的表示）。
    """
    t = BTreeFile(tmp_path / "i.btree", order=4, create=True)
    t.put(("answer", "1"), 11)
    t.put(("answer", "3"), 33)
    assert t.delete(("answer", "1"), 99) is False        # 键在、值不在
    assert t.delete(("answer", "9"), 99) is False        # 键比所有键都大
    assert t.delete(("answer", "2"), 99) is False        # 键**落在两个键中间**：
    # 这一条专门盯"找到了吗"的判据——`bisect_left` 给出的是插入位置，
    # 那个位置上有元素**不等于那个元素就是它**（写漏一次相等判断就会去删隔壁的键）。
    assert t.delete(("answer", "2"), 33) is False        # 而"33"这个值恰好挂在**隔壁**
    # 那个键（"3"）下面：只看插入位置、不比键是否相等的实现会去把隔壁那条删掉，
    # 还返回 True（实测 B27 逃过一次——上一条只查 99，隔壁的值列表里没有它，删不动）。
    assert t.get(("answer", "1")) == [11] and t.get(("answer", "3")) == [33], \
        "返回 False 的那几次不许改动树"
    assert t.delete(("answer", "1"), 11) is True
    assert t.delete(("answer", "3"), 33) is True
    assert t.get(("answer", "1")) == [] and t.get(("answer", "3")) == []
    assert t.root_page_id == 0, "删空了之后根页号要回到 0（空树）"
    t.close()
    again = BTreeFile(tmp_path / "i.btree", order=4)
    assert again.root_page_id == 0 and again.get(("answer", "1")) == []
    again.close()
```

Run: `python -m pytest -q tests/test_btree_file.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.index.btree_file'`

- [ ] **Step 2: 实现 `btree_file.py`**

```python
"""持久化 B+ 树：还掉线 4 那笔欠账。

算法照搬 `btree.py`（插入 / 分裂 / 借位 / 合并 / 范围扫描都已写好并被 fuzz 过），
**本模块只加一件事：结点住在页里**。所以这里不重复那些算法的理由，只写"落盘"这一层
为什么这么写——以及**落盘才会出现、内存版里根本不会发生的错法**（分裂后忘写父结点：
本进程内查询全对，重开就断）。

线 4 的计划表里承诺过 `btree_file.py`（结点页、分裂时的页分配、根结点变更），实施时
没有建，docstring 却写着"已在计划末尾列为后续项"，而计划末尾并没有列它。那处偏离后来
是被 `scripts/check_doc_references.py` 扫出来的。**这一轮把它真正建起来**，因为线 5 的
关系模型（主键索引与二级索引）是它的第一个真实调用方——没有调用方，自研索引永远只是
对照实验里的展品（spec §1.2）。

## 页面格式

    文件头（32 字节）
      [0:8]   MAGIC  b"SDBTREE1"
      [8:12]  order            u32
      [12:20] root_page_id     u64（0 = 空树）
      [20:28] npages           u64
      [28:32] 保留（恒 0）

    页面（PAGE_SIZE = 4096 字节）
      [0]      kind       0=leaf 1=internal
      [1:5]    n          u32    这个结点的键数
      [5:13]   next_page  u64    叶子链（内部结点恒 0）
      [13:17]  n_vals     u32    叶子的值总数（内部结点恒 0）
      [17:...] keys       n     × [u16 字节长][utf-8 的 JSON 数组]
               counts     n     × [u16]        叶子：每个键挂几个值
               values     n_vals × [u64]       叶子
               children   n+1    × [u64]       内部

**计划原文的页面格式有两处写不成**（已就地改正，见计划里的 G105）：

1. 它写的是"keys n × [u16 长度][utf-8 字节]"，编码时对非字符串键做了 `str(k)`
   ——而**这里的键是字符串元组**（`EntityKey.as_tuple()` 的产物）。`str(("a","1"))`
   落盘是 `('a', '1')`，读回来是个**字符串**，于是重开之后 `get(("a","1"))` 拿元组去
   `bisect` 一串字符串，当场 TypeError。现在键按 JSON 数组编码、解码回元组，
   **盘上读回来的键与写进去的键 `==` 且同序**。
2. 它写的是"leaf n × [u64 value]"，即"值数 = 键数"，并配了一个 `_regroup()` 声称
   "一页里同一个 key 只会出现一次"。**这句话在重复值面前是假的**，而重复值是常态
   （`voteup_count = 0` 实测 368 条）。现在每页带一个逐键值数 `counts`，
   读回来按它把值分回各自的键——否则一个键的 20 个值会被读成 20 个"只有一个值的键"。

## 四条决定

1. **页号从 1 开始，0 表示"没有"**。这样文件头里 `root_page_id = 0` 就能干净地
   表示空树，不必用 -1 那种要到处判断的哨兵。
2. **每次结点变更立刻写回该页**，不做延迟刷盘。理由是这一层的**唯一**消费者是
   索引的提交路径，而提交路径要的是"写完就能 fsync 后生效"；攒着写会把
   "哪些页还没落盘"变成一个必须跟踪的状态，而那个状态正是崩溃会咬人的地方。
3. **页面溢出当场报错**，不自动加大 order。静默加大 order 会让"同一个库用不同
   order 打开"变成合法，而 B+ 树的形状是依赖 order 的——那种不一致只在重开时才现形。
   （代价如实记在这里：**一个键的值多到一页装不下时本层装不了**。那需要"重复值溢出页"，
   即把一个键的值拆到多页，是独立的一件事；线 5 的索引键都带 `src_id`，一页装得下。）
4. **"暂时超载"的页不写盘**：先改内存里的结点，超过 order 就分裂（两半各写一次），
   否则写这一页。计划原文是"先写、再分裂"，那会让一个 `order+1` 个键的页真的落盘
   ——键长一点就当场溢出，而它本来马上就要被拆掉。

## 崩溃一致性（做到了哪一步，没做到哪一步）

`fsync()` 之前不承诺任何东西；`npages` 每次分配都先写文件头，而文件头里的页数**必须与
文件长度自洽**（打开时校验）——所以"页分配了但没写完"这种半截文件在打开时就被挡住，
不是读到半棵树。更细的崩溃（例如叶子分裂写了新页、还没写回父结点）会丢掉新页，
这一点没有做到原子：**索引是可从事实来源重建的派生结构**（spec §6 的 I-MODEL），
坏了就重建，这是本线的既定立场。

## 与内存版的关系

`btree.py` 是**独立的真值实现**（已被 fuzz 过），`tests/test_btree_file.py` 里
那两条对拍用例就是拿它当 oracle：同一批 (key, value) 喂给两棵树，逐条比。本模块
**不做**的：叶子链以外的读优化（页缓存替换策略）、空间回收（合并留下的孤儿页不回收，
交给 compaction，与行段的墓碑同理）。
"""
from __future__ import annotations

import bisect
import json
import os
import struct

PAGE_SIZE = 4096
MAGIC = b"SDBTREE1"
#: magic, order, root_page_id, npages, 保留 —— 32 字节
_HEADER = struct.Struct("<8sIQQI")
#: kind, n, next_page, n_vals —— 17 字节
_PAGE_HEAD = struct.Struct("<BIQI")
LEAF, INTERNAL = 0, 1
_U16 = struct.Struct("<H")
_U64 = struct.Struct("<Q")
_MAX_VALUE = 1 << 64


class _Page:
    __slots__ = ("page_id", "keys")

    def __init__(self, page_id: int) -> None:
        self.page_id = page_id
        self.keys: list = []


class _LeafPage(_Page):
    __slots__ = ("values", "next_page")

    def __init__(self, page_id: int) -> None:
        super().__init__(page_id)
        self.values: list[list] = []      # 与 keys 一一对应，每个是一个 value 列表
        self.next_page = 0                # 叶子链：范围扫描靠它，不每次从根下来


class _InternalPage(_Page):
    __slots__ = ("children",)

    def __init__(self, page_id: int) -> None:
        super().__init__(page_id)
        self.children: list[int] = []     # 路标：k 个键 ⇒ k+1 个孩子


class BTreeFile:
    """页式 B+ 树。键是**短字符串元组**（`EntityKey.as_tuple()` 的产物），值是 u64。

    `order` = 每个结点**最多**多少个键（内部结点则最多 order+1 个孩子）；
    结点落盘后键数下界是 `order // 2`（根除外）——删除时的借位/合并就为守这条下界。
    """

    def __init__(self, path, *, order: int = 64, create: bool = False) -> None:
        if isinstance(order, bool) or not isinstance(order, int):
            raise ValueError(f"order 必须是整数，收到 {type(order).__name__}：{order!r}")
        if order < 3:
            raise ValueError(f"order 至少为 3，收到 {order!r}（再小就不是树了）")
        if order > 0xFFFFFFFF:
            raise ValueError(f"order 超出 u32 能存的范围：{order!r}")
        self.order = order
        self._min = order // 2
        self.path = str(path)
        if create:
            self._fh = open(self.path, "w+b")
            self.root_page_id = 0
            self._npages = 0
            self._write_header()
        else:
            # **文件不存在就不许"顺手建一个空的"**：一个拼错的索引路径如果静默给出
            # 空索引，症状是"索引里就是没有这条数据"，而真相是"你打开的不是那个文件"。
            if not os.path.exists(self.path):
                raise FileNotFoundError(
                    f"索引文件不存在：{self.path}——建库要显式给 create=True")
            self._fh = open(self.path, "r+b")
            self._read_header()
        self._cache: dict[int, _Page] = {}

    # ------------------------------------------------------------ 文件头

    def _write_header(self) -> None:
        self._fh.seek(0)
        self._fh.write(_HEADER.pack(MAGIC, self.order, self.root_page_id,
                                    self._npages, 0))

    def _read_header(self) -> None:
        self._fh.seek(0)
        blob = self._fh.read(_HEADER.size)
        if len(blob) != _HEADER.size:
            raise ValueError(
                f"B+ 树文件头不完整：{self.path} 只有 {len(blob)} 字节，"
                f"文件头要 {_HEADER.size} 字节——这个文件不是一棵完整的树")
        magic, order, root, npages, _ = _HEADER.unpack(blob)
        if magic != MAGIC:
            raise ValueError(f"这不是一个 B+ 树索引文件（魔数 {magic!r}）：{self.path}")
        if order != self.order:
            raise ValueError(
                f"这个索引是用 order={order} 建的，现在用 order={self.order} 打开——"
                f"B+ 树的形状依赖 order，换一个会让树结构不一致")
        self.root_page_id = root
        self._npages = npages
        # 页数必须与文件长度自洽——半截的页文件在这里就被挡住
        want = _HEADER.size + npages * PAGE_SIZE
        got = os.path.getsize(self.path)
        if got != want:
            raise ValueError(
                f"B+ 树文件的页数与文件头不符：头里说 {npages} 页（共 {want} 字节），"
                f"实际 {got} 字节——有一页没写完")

    # ------------------------------------------------------------ 页读写

    def _offset(self, pid: int) -> int:
        return _HEADER.size + (pid - 1) * PAGE_SIZE

    def _alloc(self) -> int:
        """分配一个页号。**先把页数写进文件头**——文件头的页数与文件长度必须自洽，
        所以"分配了却没写页"这件事在下次打开时会被长度校验当场抓住。"""
        self._npages += 1
        self._write_header()
        return self._npages

    def _write_page(self, page) -> None:
        body = bytearray()
        if isinstance(page, _LeafPage):
            flat = [value for values in page.values for value in values]
            body += _encode_keys(page.keys)
            for values in page.values:
                body += _U16.pack(len(values))
            for value in flat:
                body += _U64.pack(value)
            head = _PAGE_HEAD.pack(LEAF, len(page.keys), page.next_page, len(flat))
        else:
            body += _encode_keys(page.keys)
            for child in page.children:
                body += _U64.pack(child)
            head = _PAGE_HEAD.pack(INTERNAL, len(page.keys), 0, 0)
        blob = head + bytes(body)
        if len(blob) > PAGE_SIZE:
            raise ValueError(
                f"页 {page.page_id} 溢出：{len(blob)} > {PAGE_SIZE} 字节——order={self.order} "
                f"太大，或者键太长（一页能装多少由键长与 order 一起决定）")
        self._fh.seek(self._offset(page.page_id))
        self._fh.write(blob + b"\x00" * (PAGE_SIZE - len(blob)))
        self._cache[page.page_id] = page

    def _read_page(self, pid: int):
        if pid in self._cache:
            return self._cache[pid]
        self._fh.seek(self._offset(pid))
        blob = self._fh.read(PAGE_SIZE)
        if len(blob) != PAGE_SIZE:
            raise ValueError(
                f"页 {pid} 读不完整：只读到 {len(blob)} 字节，"
                f"应为 {PAGE_SIZE}——它指向了文件外（或者是半截的页文件）")
        kind, n, next_page, n_vals = _PAGE_HEAD.unpack_from(blob, 0)
        # 写盘时键数一定 ≤ order（分裂在写之前发生），所以这条能挡住坏掉的页头
        if n > self.order:
            raise ValueError(
                f"页 {pid} 的页头坏了：它说这个结点有 {n} 个键，超过 order={self.order}")
        pos = _PAGE_HEAD.size
        keys, pos = _decode_keys(blob, pos, n, pid)
        if kind == LEAF:
            counts = []
            for _ in range(n):
                (count,) = _U16.unpack_from(blob, pos)
                pos += _U16.size
                counts.append(count)
            if sum(counts) != n_vals:
                raise ValueError(
                    f"页 {pid} 的值数与逐键计数不符：页头说 {n_vals} 个值，"
                    f"逐键加起来是 {sum(counts)} 个——这一页坏了")
            page = _LeafPage(pid)
            page.keys = keys
            page.next_page = next_page
            page.values = []
            for count in counts:
                values = []
                for _ in range(count):
                    (value,) = _U64.unpack_from(blob, pos)
                    pos += _U64.size
                    values.append(value)
                page.values.append(values)
        elif kind == INTERNAL:
            if n_vals != 0:
                raise ValueError(f"页 {pid} 是内部结点却有 {n_vals} 个值——页头坏了")
            page = _InternalPage(pid)
            page.keys = keys
            page.children = []
            for _ in range(n + 1):
                (child,) = _U64.unpack_from(blob, pos)
                pos += _U64.size
                page.children.append(child)
        else:
            raise ValueError(f"页 {pid} 的类型字段是 {kind}，不认识（只认 0=叶子 1=内部）")
        self._cache[pid] = page
        return page

    # ------------------------------------------------------------ 写

    def put(self, key, value) -> None:
        """插入 (key, value)。**重复键是常态**：同一个键下挂一个值列表。"""
        key = _check_key(key, where="B+ 树的键")
        value = _check_value(value)
        if self.root_page_id == 0:
            leaf = _LeafPage(self._alloc())
            self._write_page(leaf)                  # 先把页写出去（文件才会变长）
            self.root_page_id = leaf.page_id
            self._write_header()
        split = self._put(self.root_page_id, key, value)
        if split is not None:
            mid, right_pid = split
            new_root = _InternalPage(self._alloc())
            new_root.keys = [mid]                   # 叶子分裂复制上来的键：留着做路标
            new_root.children = [self.root_page_id, right_pid]
            self._write_page(new_root)
            self.root_page_id = new_root.page_id
            self._write_header()

    def _put(self, pid: int, key, value):
        """返回 None，或 (分出去的路标键, 新的右结点页号)。"""
        page = self._read_page(pid)
        if isinstance(page, _LeafPage):
            i = bisect.bisect_left(page.keys, key)
            if i < len(page.keys) and page.keys[i] == key:
                page.values[i].append(value)
            else:
                page.keys.insert(i, key)
                page.values.insert(i, [value])
            if len(page.keys) > self.order:
                return self._split_leaf(page)       # 分裂里会把两半都写回
            self._write_page(page)
            return None

        i = bisect.bisect_right(page.keys, key)
        split = self._put(page.children[i], key, value)
        if split is None:
            return None
        mid, right_pid = split
        page.keys.insert(i, mid)
        page.children.insert(i + 1, right_pid)
        if len(page.keys) > self.order:
            return self._split_internal(page)
        self._write_page(page)                      # ← 父结点**必须**写回
        return None

    def _split_leaf(self, leaf: _LeafPage):
        mid = len(leaf.keys) // 2
        right = _LeafPage(self._alloc())
        right.keys = leaf.keys[mid:]
        right.values = leaf.values[mid:]
        leaf.keys = leaf.keys[:mid]
        leaf.values = leaf.values[:mid]
        right.next_page = leaf.next_page
        leaf.next_page = right.page_id
        self._write_page(right)
        self._write_page(leaf)
        return right.keys[0], right.page_id          # **复制**上去（B+ 树的关键性质）

    def _split_internal(self, node: _InternalPage):
        mid = len(node.keys) // 2
        up = node.keys[mid]
        right = _InternalPage(self._alloc())
        right.keys = node.keys[mid + 1:]
        right.children = node.children[mid + 1:]
        node.keys = node.keys[:mid]
        node.children = node.children[:mid + 1]
        self._write_page(right)
        self._write_page(node)
        return up, right.page_id                     # **移动**上去（内部结点的键只是路标）

    def delete(self, key, value) -> bool:
        """删掉 (key, value) 这一条。返回是否真的删到了。

        这个键没有值了 ⇒ 键本身也从叶子里去掉（否则范围扫描会扫出一个空键）。
        """
        key = _check_key(key, where="B+ 树的键")
        value = _check_value(value)
        if self.root_page_id == 0:
            return False
        found, path = self._find(self.root_page_id, key, [])
        if not found:
            return False
        page = self._read_page(path[-1])
        i = bisect.bisect_left(page.keys, key)
        if value not in page.values[i]:
            # **键在、值不在**：这不是"删掉了"，要如实返回 False。
            # （计划原文这里直接 `page.values[i].remove(value)`，于是 `delete()` 声称
            # 返回 bool，实际对一个不存在的值抛的是 ValueError。）
            return False
        page.values[i].remove(value)
        if not page.values[i]:
            page.keys.pop(i)
            page.values.pop(i)
        self._write_page(page)
        self._rebalance(path)
        return True

    def _find(self, pid: int, key, path: list):
        """从 `pid` 走到叶子。返回 (键在不在这棵树里, 根到叶子的页号路径)。"""
        page = self._read_page(pid)
        path.append(pid)
        if isinstance(page, _LeafPage):
            i = bisect.bisect_left(page.keys, key)
            return (i < len(page.keys) and page.keys[i] == key), path
        i = bisect.bisect_right(page.keys, key)
        return self._find(page.children[i], key, path)

    def _rebalance(self, path: list[int]) -> None:
        """自底向上修欠载：能借就借，借不到就合并。

        **功能上看不见**——不做它查询结果照样对（路标只是下界，删掉一个键只会让下界
        变松，不会让搜索走错子树），树会退化成"一串几乎空的叶子"。所以它**只能靠叶子
        占用率**来测：`leaf_key_counts()` 是给它准备的读数。线 4 的 G7 记过一次同类事故
        ——当时那条用例断言的是**树高**，而不做再平衡时树高**恰好不变**，变异体照样绿。
        """
        while len(path) > 1:
            child = self._read_page(path[-1])
            if len(child.keys) >= self._min:
                break
            parent = self._read_page(path[-2])
            idx = parent.children.index(path[-1])
            left = self._read_page(parent.children[idx - 1]) if idx > 0 else None
            right = (self._read_page(parent.children[idx + 1])
                     if idx + 1 < len(parent.children) else None)
            if left is not None and len(left.keys) > self._min:
                self._borrow_from_left(parent, idx, left, child)
                break
            if right is not None and len(right.keys) > self._min:
                self._borrow_from_right(parent, idx, child, right)
                break
            if left is not None:
                self._merge(parent, idx - 1)
            elif right is not None:
                self._merge(parent, idx)
            else:
                break
            path.pop()
        self._shrink_root()

    def _borrow_from_left(self, parent, idx: int, left, node) -> None:
        if isinstance(node, _LeafPage):
            node.keys.insert(0, left.keys.pop())
            node.values.insert(0, left.values.pop())
            parent.keys[idx - 1] = node.keys[0]      # 叶子：父结点的路标跟着换
        else:
            node.keys.insert(0, parent.keys[idx - 1])
            parent.keys[idx - 1] = left.keys.pop()
            node.children.insert(0, left.children.pop())
        self._write_page(left)
        self._write_page(node)
        self._write_page(parent)

    def _borrow_from_right(self, parent, idx: int, node, right) -> None:
        if isinstance(node, _LeafPage):
            node.keys.append(right.keys.pop(0))
            node.values.append(right.values.pop(0))
            parent.keys[idx] = right.keys[0]
        else:
            node.keys.append(parent.keys[idx])
            parent.keys[idx] = right.keys.pop(0)
            node.children.append(right.children.pop(0))
        self._write_page(right)
        self._write_page(node)
        self._write_page(parent)

    def _merge(self, parent, i: int) -> None:
        """把 children[i+1] 并进 children[i]，并从父结点里去掉那个路标。

        被并掉的那一页**留在文件里不再可达**（空间不回收，交给 compaction——
        与行段的墓碑同理；页数照算，所以文件长度的自洽校验仍然成立）。
        """
        left = self._read_page(parent.children[i])
        right = self._read_page(parent.children[i + 1])
        if isinstance(left, _LeafPage):
            left.keys.extend(right.keys)
            left.values.extend(right.values)
            left.next_page = right.next_page
        else:
            left.keys.append(parent.keys[i])         # 内部结点合并要多带一个路标下来
            left.keys.extend(right.keys)
            left.children.extend(right.children)
        parent.keys.pop(i)
        parent.children.pop(i + 1)
        self._write_page(left)
        self._write_page(parent)

    def _shrink_root(self) -> None:
        """根只剩一个孩子 ⇒ 降一层（否则树会虚高）；根空了 ⇒ 回到空树。"""
        while self.root_page_id:
            root = self._read_page(self.root_page_id)
            if isinstance(root, _InternalPage) and len(root.children) == 1:
                self.root_page_id = root.children[0]
                self._write_header()
                continue
            if isinstance(root, _LeafPage) and not root.keys:
                self.root_page_id = 0
                self._write_header()
            return

    # ------------------------------------------------------------ 读

    def get(self, key) -> list:
        """这个键下的全部值（**副本**——调用方改它不该改到树的结构）。"""
        key = _check_key(key, where="B+ 树的键")
        page = self._descend(key)
        if page is None:
            return []
        i = bisect.bisect_left(page.keys, key)
        if i < len(page.keys) and page.keys[i] == key:
            return list(page.values[i])
        return []

    def range(self, low, high) -> list:
        """`[low, high)` 内的全部 (key, value)，按 key 升序。

        **走叶子链而不是每次从根下来**——这是 B+ 树把叶子串起来的全部意义。
        两种写法结果逐条相同，差别只在代价上（内存版的 `btree.py` 用 `node_visits`
        把这件事钉住了；页式版本要是也从根下来，多出来的是页读次数）。
        """
        low = _check_key(low, where="范围下界的键")
        high = _check_key(high, where="范围上界的键")
        out: list = []
        for page in self._leaf_chain(self._leaf_for(low)):
            for k, values in zip(page.keys, page.values):
                if k < low:
                    continue
                if k >= high:
                    return out
                out.extend((k, value) for value in values)
        return out

    def _descend(self, key):
        """找到该放 `key` 的那一页叶子；空树返回 None。"""
        if self.root_page_id == 0:
            return None
        pid = self.root_page_id
        while True:
            page = self._read_page(pid)
            if isinstance(page, _LeafPage):
                return page
            pid = page.children[bisect.bisect_right(page.keys, key)]

    def _leaf_for(self, key) -> int:
        """`range` 的起点：`low` 该落在哪一页叶子上。空树返回 0。"""
        if self.root_page_id == 0:
            return 0
        pid = self.root_page_id
        while True:
            page = self._read_page(pid)
            if isinstance(page, _LeafPage):
                return pid
            pid = page.children[bisect.bisect_right(page.keys, key)]

    # ------------------------------------------------------------ 读数

    def _leftmost_leaf(self) -> int:
        """叶子链的起点页号；空树返回 0。"""
        if self.root_page_id == 0:
            return 0
        pid = self.root_page_id
        while True:
            page = self._read_page(pid)
            if isinstance(page, _LeafPage):
                return pid
            pid = page.children[0]

    def _leaf_chain(self, pid: int):
        """从 `pid` 沿叶子链逐个产出叶子页（`pid == 0` 就结束）。

        `range` / `leaf_key_counts` / `stats` 三处读的都是这条链，所以只有这一处
        判断"链上出现内部结点"——那说明链坏了（合并时漏改 `next_page` 就是这个症状）。
        """
        while pid:
            page = self._read_page(pid)
            if not isinstance(page, _LeafPage):
                raise ValueError(
                    f"叶子链上的页 {pid} 不是叶子——链断了（内部结点不该出现在这条链上）")
            yield page
            pid = page.next_page

    def leaf_key_counts(self) -> list[int]:
        """沿叶子链读每一页的键数（`range` 走的就是这条链）。

        **这是 `_rebalance` 唯一的可观测形式**：不做再平衡时结果一条不差，
        只有"有些叶子几乎空了"能看出来（线 4 的 G7）。
        """
        return [len(page.keys) for page in self._leaf_chain(self._leftmost_leaf())]

    def stats(self) -> dict:
        """树高、结点数、叶子键数范围、条目数——与内存版 `btree.py` 的读数同名同义。"""
        counts = self.leaf_key_counts()
        entries = sum(len(values) for page in self._leaf_chain(self._leftmost_leaf())
                      for values in page.values)
        leaves = len(counts)
        nodes = 0
        height = 0
        stack = [(self.root_page_id, 1)] if self.root_page_id else []
        while stack:
            pid, depth = stack.pop()
            nodes += 1
            height = max(height, depth)
            page = self._read_page(pid)
            if isinstance(page, _InternalPage):
                stack.extend((child, depth + 1) for child in page.children)
        return {
            "order": self.order,
            "height": height,
            "nodes": nodes,
            "entries": entries,
            "leaves": leaves,
            "leaf_keys_min": min(counts) if counts else 0,
            "leaf_keys_max": max(counts) if counts else 0,
            "npages": self._npages,
        }

    # ------------------------------------------------------------ 提交

    def fsync(self) -> None:
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        if not self._fh.closed:
            self.fsync()
            self._fh.close()


def _check_key(key, *, where: str) -> tuple:
    """键必须是**非空的字符串元组**（JSON 回来可能是 list，收下并转成元组）。

    `is not None` 先于类型校验（仓库规矩第 2 条）：`None` 单独说。
    """
    if key is None:
        raise ValueError(f"{where} 不能是 None（它不是一个键）")
    if isinstance(key, (tuple, list)):
        if not key:
            raise ValueError(f"{where} 不能是空元组（空键不是谁的身份）")
        if all(isinstance(part, str) for part in key):
            return tuple(key)
    raise ValueError(
        f"{where} 必须是短字符串元组（`EntityKey.as_tuple()` 的产物），"
        f"收到 {type(key).__name__}：{key!r}")


def _check_value(value, *, where: str = "值") -> int:
    """值是 u64：索引里存的是 row_id / 页号一类的东西。**bool 不是 id。**"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}必须是整数，收到 {type(value).__name__}：{value!r}")
    if not 0 <= value < _MAX_VALUE:
        raise ValueError(f"{where}超出 u64 的范围：{value!r}")
    return value


def _encode_keys(keys) -> bytes:
    out = bytearray()
    for key in keys:
        blob = json.dumps(list(key), ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8")
        if len(blob) > 0xFFFF:
            raise ValueError(
                f"键太长（{len(blob)} 字节）：B+ 树的键必须是短字符串元组")
        out += _U16.pack(len(blob)) + blob
    return bytes(out)


def _decode_keys(blob: bytes, pos: int, n: int, pid: int):
    keys = []
    for index in range(n):
        if pos + _U16.size > len(blob):
            raise ValueError(f"页 {pid} 的第 {index + 1} 个键连长度前缀都越过了页边界")
        (length,) = _U16.unpack_from(blob, pos)
        pos += _U16.size
        if pos + length > len(blob):
            raise ValueError(
                f"页 {pid} 的第 {index + 1} 个键说它长 {length} 字节，越过了页边界")
        keys.append(_bytes_to_key(blob[pos: pos + length], pid))
        pos += length
    return keys, pos


def _bytes_to_key(blob: bytes, pid: int) -> tuple:
    try:
        value = json.loads(blob.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"页 {pid} 里的键解不出来：{blob[:40]!r}") from exc
    if not isinstance(value, list) or not all(isinstance(part, str) for part in value):
        raise ValueError(f"页 {pid} 里的键不是一个字符串数组：{value!r}")
    return tuple(value)
```

> **这一节原来有一处故意的反面样本**（已按计划要求删除，见 G105）：`_find` 里的
> `value_ok(page, i)` 与那个三元表达式是**废话**——`_find` 只需要判断"键在不在"，
> 值是否存在由 `delete` 自己判断。留它在计划里是为了让实施者认出这一类东西：
> **一段谁都不需要、却看起来在做事的分支**（spec §1.2 要根治的病）。
> 实施时删掉它、只留 `return (i < len(page.keys) and page.keys[i] == key), path`——
> 上面那段样例现在就是这么写的。

- [ ] **Step 3: 运行测试**

Run: `python -m pytest -q tests/test_btree_file.py`
Expected: `30 passed`（计划原文写的是 7 条；实施时按"每条判据都要能区分对错"补到 30 条，
其中三条是**变异体逃过一轮之后补的**：根分裂当场写头、键数超过 order 的坏页、删到隔壁键）

- [ ] **Step 4: 变异测量**

| 变异 | 该被哪条用例杀 | 实测 |
|---|---|---|
| 分裂后**不写回父结点**（去掉 `_put` 里那句 `self._write_page(page)`） | `test_a_split_writes_the_parent_back` | **杀，但计划那条 6 键用例杀不掉**：6 个键触发的是**根**叶子的分裂，新根由 `put()` 自己显式写出，`_put()` 里那句"写回父结点"根本没被执行到（单独探过：6 键那条 **PASSED**，插 60 键并先断言树高 ≥ 3 的那条 **FAILED**） |
| 根分裂后不更新文件头 | `test_the_header_is_written_the_moment_the_root_splits` | **杀，但计划指定那条杀不掉**：它后面还有很多次页分配，而 `_alloc()` 每次都会顺手把文件头写对（实测逃过一轮） |
| `_read_header` 不校验文件长度 | `test_a_truncated_page_file_is_refused_not_half_read` | 杀 |
| 叶子分裂时把中位键**移动**而不是复制 | `test_it_agrees_with_the_in_memory_tree` | 杀 |
| `_rebalance` 改成 `pass` | `test_deleting_does_not_degrade_the_tree`（**叶子键数下界**，不是树高） | 杀 |
| `range` 恒返回空 | `test_everything_survives_close_and_reopen` / `test_every_key_and_every_leaf_agrees_with_the_memory_tree` | **杀，但计划那个区间断言杀不掉**：`("answer","50") > ("answer","150")`——字典序下那两个端点是**反的**，`[low, high)` 是空区间，"两个空列表相等"当然成立（实测逃过一轮） |

> **`_rebalance` 那条的正确判据**（线 4 的 G7 记过一次同类事故："删除不做再平衡"这个
> 变异体杀不死专门为它写的用例——当时断言的是树高，而不做再平衡时树高恰好不变）。
> 这一轮用**叶子的键数下界**：删掉一半条目后沿叶子链读每页键数，`order=4 ⇒ 非根叶子
> 至少 2 个键`（这个 2 是从 order 推的，不是抄实现的内部常量）。页式版本的等价读数是
> `leaf_key_counts()` / `stats()`，样例里已经有了。

完整测量：`scripts/mutation_line5_task3_btree_file.py`——**28 条变异 + 2 条反向 canary**，
实测 **28/28 杀死**、2 条 canary 存活（每条先用 `inspect.getsource` + `sentidb.__file__`
证明变异真的被加载；"目标用例没杀"的会再跑全量并做**还原后基线复核**）。

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/index/btree_file.py tests/test_btree_file.py
git commit -m "feat(index): 持久化 B+ 树（结点页 + 根结点变更 + 崩溃拒绝半棵树）——补上线 4 的欠账"
```

---

## Task 4: 关系段 —— 变长行存储

**Files:** `src/sentidb/storage/row_segment.py`（新）、`tests/test_row_segment.py`（新）

关系行是**变长**的（实测正文字数 min 28 / 中位 180 / p95 4,765 / max 38,087），与向量的定长行不同。沿用同一套**追加 + 墓碑 + 封存**模式。

> ## ⚠️ 本节下面的样例代码**两条跑不起来 + 一条接口不存在**（已实施完毕，见 **G106**）
>
> 这一节也是计划动工前写的。三处都不是笔误，而且**两处不报错、只是静默做错事**：
>
> | 计划里写的 | 真实情况 |
> |---|---|
> | `seg2 = RowSegment(p)` 写在 `pytest.raises` **块外**，块里才 `read(4)` | **截断是打开时（`_scan`）发现的**：异常来自构造函数，`pytest.raises` 根本看不到它（用例 error）。两条截断用例都改成在 `raises` 里**构造** |
> | `d.add_segment(kind="row", name="rel-0001", rows=0)` / `d.commit(seal=True)` / `again.segments` | 与 **G103** 是同一批：`add_segment`/`commit(seal=True)` 不存在，段名 `rel-0001` 不合法（必须是 `seg-NNNN`），段表对外是 `refs`。真实入口是 `create(kinds=…)` + `commit(refs)`，路径一律走 `paths_of()` |
> | 变异表第 4 条："若上限被去掉，超长写会**静默截断**" | **不会静默**：`struct.pack("<I", 2**32)` 当场 `struct.error`。上限真正的功能是**拒绝**（`append` 直接报错、绝不截断）与**给出对的错误信息**，见 G106 |
>
> 实施读数：`tests/test_row_segment.py` **18 条**；变异 **16/16 杀死** + 2 条反向 canary 存活。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_row_segment.py
"""变长行存储。

与向量段的三处不同，也就是这个模块全部的难点：
1. **行长不定** ⇒ 必须靠长度前缀切行，而长度前缀本身可能被截断
2. **正文可以有 38,087 字**（实测 max）⇒ 载荷上限不是"一页"，是"多大都能装"
3. **墓碑之后行号不变** ⇒ 删中间一行不能挪动后面任何一行

第二条容易被忽略：向量段一页一行（定长），照抄那个写法会让长正文写不下。
"""
import pytest
from sentidb.storage.row_segment import RowSegment, MAX_PAYLOAD


def test_zero_one_and_a_huge_row_all_round_trip(tmp_path):
    """0 字节、1 字节、64KB —— **极值都要真的写一遍**。

    只测"正常长度"的话，长度前缀的边界（0 与 65535 附近）永远测不到。
    """
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    payloads = [b"", b"x", b"y" * 64 * 1024, b"z" * MAX_PAYLOAD]
    for p in payloads:
        seg.append(p)
    for i, p in enumerate(payloads):
        assert seg.read(i) == p, f"第 {i} 行读回来不一样"
    seg.close()


def test_a_truncated_tail_names_the_row_it_died_on(tmp_path):
    """少半个载荷 ⇒ 报中文错**并指出第几行**，不是读到半个 JSON。

    指出行号很关键：装载是批量跑的，一句"文件坏了"没法定位到哪条数据。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    for i in range(5):
        seg.append(f"row-{i}".encode())
    seg.close()
    raw = p.read_bytes()
    p.write_bytes(raw[:-3])                      # 把最后一行砍掉 3 字节
    # **截断是在打开时发现的**（`_scan` 逐行校验长度前缀）：构造要写在 raises 里
    with pytest.raises(ValueError, match="第 5 行（行号 4）"):
        RowSegment(p)


def test_a_tombstone_does_not_move_any_other_row(tmp_path):
    """删掉中间一行，**其余行的行号一个都不动**。

    行号即 `row_id`，而 `row_id` 是索引指向的位置。挪动它 = 所有索引全部失效。
    """
    seg = RowSegment(tmp_path / "rel-0001.rows", create=True)
    for i in range(6):
        seg.append(f"row-{i}".encode())
    seg.tombstone(2)
    assert seg.read(2) is None
    for i in (0, 1, 3, 4, 5):
        assert seg.read(i) == f"row-{i}".encode(), f"删了第 2 行之后第 {i} 行变了"
    seg.close()


def test_the_declared_length_must_match_the_payload(tmp_path):
    """长度前缀与实际载荷不符 ⇒ 拒绝。

    这是"少半个载荷"的另一面：**前缀说 100、实际只有 50**。
    两种都要挡，因为它们由不同的写法产生（截断 vs 写错前缀）。
    """
    p = tmp_path / "rel-0001.rows"
    seg = RowSegment(p, create=True)
    seg.append(b"abcdef")
    seg.close()
    raw = bytearray(p.read_bytes())
    raw[0:4] = (100).to_bytes(4, "little")       # 前缀改成 100，载荷还是 6
    p.write_bytes(bytes(raw))
    # 同上：前缀说 100、文件只有 10 字节 ⇒ **打开时**就拒（不是读到半截）
    with pytest.raises(ValueError, match="长度前缀"):
        RowSegment(p)


def test_it_shares_one_commit_with_a_vector_segment(tmp_path):
    """**Task 1 的能力在这里第一次被真的用上**：一次 commit 同时封存两种段。

    这条是"一个提交点覆盖多种模型"的行为判据（spec §4.2）——
    不是"段表里能写两个 kind"，是**真的同时提交**。
    """
    from sentidb.storage.segment_kind import kinds_in
    from sentidb.storage.segments import SegmentDirectory, SegmentRef
    d = SegmentDirectory.create(tmp_path, first_doc_id=0, kinds=("vector", "row"))
    # 关系段的路径从 `paths_of()` 取（拼路径的唯一出处），它只多一个 `.rows` 主文件
    row_path = d.paths_of("seg-0002")[0]
    assert row_path.name == "seg-0002.rows"
    with RowSegment(row_path, create=True) as seg:
        for i in range(3):
            seg.append(f"正文 {i}".encode())
    d.commit((SegmentRef("seg-0001", 0, True, "vector"),
              SegmentRef("seg-0003", 2, False, "vector"),
              SegmentRef("seg-0002", 0, False, "row")))
    again = SegmentDirectory.load(tmp_path)
    assert kinds_in(again) == {"vector", "row"}, f"一次提交之后只看到 {kinds_in(again)}"
    rows = RowSegment(again.paths_of("seg-0002")[0])
    assert [rows.read(i) for i in range(3)] == [f"正文 {i}".encode() for i in range(3)]
    rows.close()
```

Run: `python -m pytest -q tests/test_row_segment.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.storage.row_segment'`

- [ ] **Step 2: 实现 `row_segment.py`**

```python
# src/sentidb/storage/row_segment.py
"""变长行段：关系模型的行存储。

## 与向量段的三处不同

| | 向量段 | 行段 |
|---|---|---|
| 行长 | 定长 `dim×4` | **变长**（实测 0 ~ 38,087 字） |
| 定位 | `行号 × 行长` 直接算偏移 | 必须**顺序切行**才能找到第 N 行 |
| 页 | 一页一行 | 一"页"多行，靠长度前缀切 |

**第二条是最容易照抄错的地方**：向量段 `read(i)` 是 `seek(i * row_bytes)`，
行段不能这么写——必须从头扫。所以本模块维护一个**行偏移索引**（内存里），
它只用于加速定位，**不是事实来源**（事实来源是那串字节本身）。

## 一条必须守住的约定

**行号即 `row_id`，而 `row_id` 是索引指向的位置。**
所以墓碑**绝不挪动任何行**：删第 2 行只写一条墓碑记录，第 3 行还是第 3 行。
挪动它 = 所有索引全部失效，而且是静默失效（索引还在，只是指错了）。
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

MAX_PAYLOAD = 16 * 1024 * 1024          # 16 MB：远超实测 max（38,087 字），但挡住失控写
_LEN = struct.Struct("<I")              # 行长前缀，u32


class RowSegment:
    """追加式变长行段。

    文件布局：`[u32 长度][载荷]` 重复。**没有文件头**——第一行就是第一行，
    偏移从 0 开始。加文件头会让"行号 → 偏移"多一层间接，而这一层没有收益。
    """

    def __init__(self, path, *, create: bool = False) -> None:
        self.path = Path(path)
        if create:
            # create=True 撞上一个非空文件要**拒绝**：`w+b` 会静默清空已提交的行，
            # 而"重新建库"与"把提交过的行删掉"是两件事（G106）
            if self.path.is_file() and self.path.stat().st_size > 0:
                raise ValueError(f"create=True 却给了一个非空的段文件：{self.path}")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, "w+b", buffering=0)
        elif self.path.is_file():
            # buffering=0：Python 的读缓冲会在外部截断之后继续拿旧字节服务读
            self._fh = open(self.path, "r+b", buffering=0)
        else:
            # 拼错路径时静默建一个空段，比报错危险得多（空段看起来像"还没有数据"）
            raise FileNotFoundError(f"行段文件不存在：{self.path}（要新建请显式 create=True）")
        self._offsets: list[int] = []       # 行号 → 字节偏移（加速用，不是事实来源）
        self._tombstones: set[int] = set()
        self._scan()

    # ------------------------------------------------------------ 扫描

    def _scan(self) -> None:
        """从头扫一遍，建行偏移表。

        **扫描必须严格校验每一行的长度前缀**——不校验的话，一个被截断的文件
        会被读成一串错位的"行"，而错位的行**看起来像合法数据**。
        """
        self._offsets.clear()
        size = self.path.stat().st_size
        self._fh.seek(0)
        pos = 0
        while pos < size:
            self._offsets.append(pos)
            raw = self._fh.read(_LEN.size)
            if len(raw) != _LEN.size:
                raise ValueError(
                    f"行段的第 {len(self._offsets)} 行连长度前缀都不完整：{self.path}")
            (ln,) = _LEN.unpack(raw)
            if ln > MAX_PAYLOAD:
                raise ValueError(
                    f"行段第 {len(self._offsets)} 行的长度前缀说是 {ln} 字节，"
                    f"超过上限 {MAX_PAYLOAD}——文件很可能损坏了")
            pos += _LEN.size + ln
            if pos > size:
                raise ValueError(
                    f"行段的第 {len(self._offsets)} 行被截断了："
                    f"长度前缀要 {ln} 字节，文件只到 {size}")
            self._fh.seek(pos)

    # ------------------------------------------------------------ 写

    def append(self, payload: bytes) -> int:
        # 类型与上限的校验**全部先于写盘**：先写前缀再发现载荷不是字节，盘上就留下
        # 一条"前缀在、载荷不在"的半截行——它让后面每一行的切分都错位（G106）
        if payload is None:
            raise ValueError('append 的载荷不能是 None（要写空行请写 b""）')
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise ValueError(f"append 的载荷必须是字节，收到 {type(payload).__name__}")
        payload = bytes(payload)
        if len(payload) > MAX_PAYLOAD:
            raise ValueError(
                f"一行 {len(payload)} 字节，超过上限 {MAX_PAYLOAD}（拒绝，不截断）")
        self._fh.seek(0, os.SEEK_END)
        offset = self._fh.tell()
        self._fh.write(_LEN.pack(len(payload)))
        self._fh.write(payload)
        self._fh.flush()
        self._offsets.append(offset)
        return len(self._offsets) - 1        # row_id

    def tombstone(self, row_id: int) -> None:
        if row_id is None:
            raise ValueError("墓碑的行号不能是 None（None 不是行号）")
        if isinstance(row_id, bool) or not isinstance(row_id, int):
            raise ValueError(f"墓碑的行号必须是整数，收到 {type(row_id).__name__}")
        if not 0 <= row_id < len(self._offsets):
            raise IndexError(f"行号越界：{row_id}（当前共 {len(self._offsets)} 行）")
        self._tombstones.add(row_id)

    # ------------------------------------------------------------ 读

    def read(self, row_id: int) -> bytes | None:
        # 行号的类型与范围（`None`/`True` 先判：`tombstone(True)` 会静默删掉第 1 行）
        if row_id is None:
            raise ValueError("读的行号不能是 None（None 不是行号）")
        if isinstance(row_id, bool) or not isinstance(row_id, int):
            raise ValueError(f"读的行号必须是整数，收到 {type(row_id).__name__}")
        if not 0 <= row_id < len(self._offsets):
            raise IndexError(f"行号越界：{row_id}（当前共 {len(self._offsets)} 行）")
        if row_id in self._tombstones:
            return None
        start = self._offsets[row_id]
        # **严格读**：`self._fh.read(4)` 在文件被外部截断时会短读，而
        # `_LEN.unpack` 收到少于 4 字节会抛 `struct.error`（不是人话）；
        # 载荷那一次同样要判长度，否则返回的是半截 JSON（G106 裁定二）
        prefix = self._read_exact(start, _LEN.size)
        (ln,) = _LEN.unpack(prefix)
        if ln > MAX_PAYLOAD:
            raise ValueError(f"第 {row_id} 行的长度前缀说是 {ln} 字节，超过上限 {MAX_PAYLOAD}")
        blob = self._read_exact(start + _LEN.size, ln)
        if len(blob) != ln:
            raise ValueError(
                f"行段第 {row_id} 行的长度前缀说是 {ln} 字节，只读到 {len(blob)}"
                f"——前缀与实际载荷不符（文件被外部截断？）")
        return blob

    def _read_exact(self, start: int, n_bytes: int) -> bytes:
        """从 `start` 起尽力读，**判短留给调用方**（打开时与读取时的错误信息不一样）。"""
        self._fh.seek(start)
        chunks: list[bytes] = []
        remaining = n_bytes
        while remaining > 0:
            chunk = self._fh.read(remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def __len__(self) -> int:
        return len(self._offsets)

    @property
    def live(self) -> int:
        return len(self._offsets) - len(self._tombstones)

    def fsync(self) -> None:
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        if not self._fh.closed:
            self.fsync()
            self._fh.close()
```

- [ ] **Step 3: 运行测试**

Run: `python -m pytest -q tests/test_row_segment.py`
Expected: `5 passed`

- [ ] **Step 4: 变异测量**

| 变异 | 该被哪条用例杀 |
|---|---|
| `_scan` 不校验 `pos > size` | `test_a_truncated_tail_names_the_row_it_died_on` |
| `read` 不校验实际读到的字节数 | 同上 |
| 墓碑改成"物理删除并挪动后面所有行" | `test_a_tombstone_does_not_move_any_other_row` |
| 长度前缀不校验上限 | 没有任何一条（**等价变异**）：去掉它之后截断/错位照样被边界检查抓住，只是错误信息从"文件很可能损坏了"变成"被截断了"。它真正的功能是 `append` 对超限载荷**直接拒绝、绝不截断**（见 G106 裁定三） |

- [ ] **Step 5: 提交**

```bash
git add src/sentidb/storage/row_segment.py tests/test_row_segment.py
git commit -m "feat(storage): 变长行段（长度前缀 + 行号不因墓碑挪动）"
```

---

## Task 5: 关系模型的读写与索引

> ## ⚠️ 本节下面的样例代码**有五处跑不起来**（已实施完毕并**就地改正**，见 **G107**）
>
> 这一节是计划**动工前**写的；下面 Step 1/Step 2 的代码块现在**就是仓库里那份**（逐字同源）。
> 原来的样例里有两处会**静默给出错答案**、两处**必红**（其中一处是本节自己的夹具第一行就红），
> 还有一处让**判据恒真**：
>
> | 计划原文写的 | 为什么错 | 真实做法 |
> |---|---|---|
> | `_idx_key(值) = (kind, str(值))`，`scan_index` 用 `k[1]` 反推实体（Task 2 就已经算出来，见 **G104 推论**） | **`k[1]` 是"被扫的那一列的值"**。扫数值列时它**不报错**，静默把赞同数当回答 id 返回（`EntityKey("answer","50")` 对 bigint 型 kind 合法）；本节用例会拿到 `[50…110]` 而不是 `[1005…1011]` | 键是 `(kind, 值的保序形式, src_id)`；第三段是**可逆**的 `str(src_id)`（`_sort_key` 那一段反推不回 id——实测 `1005` 编成 `"0041005"`） |
> | `_sort_key(value) = str(value)`，并声称"必须与 `EntityKey.as_tuple()` 用同一套规则" | **字典序不是数值序**（`"100" < "50"`）。那句话只对**身份**成立（身份只需要一个全序）；列值的范围端点要比大小——实测 `range(50, 120)` 在字典序下只命中 **5** 条（50/60/70/80/90）而不是 7 条，**而一条错都不报** | 非负整数用"位数前缀 + 数字"编码（`9→"0019"`、`10→"00210"`、`100→"003100"`，字典序恰好是数值序）；负数**当场报错**（定宽补码没做，静默按字典序排就是上面那条错的重演） |
> | `_load()` 无条件放在 `__init__` 里，缺 `schema.json` 就抛 | 本节自己的夹具是**先构造、再 `create()`**——第一行就红（`FileNotFoundError`） | 目录里没有 schema.json 就当作"还没 create 的空目录"：构造合法，任何需要 schema 的动作**当场报错**（不是静默当成空库） |
> | `put_row` 给"每一个有值的列"都建索引 | `BTreeFile` 的键有上限：一页 4096 字节，在 `order` 个键 + 各自 u64 值的约束下只装 `max_key_bytes(order)` 字节。**正文实测最长 38,087 字**（≈114KB utf-8）——拿它当键不是"慢"，是**页面溢出**（写盘时才炸，那时半条已经落段） | 索引集合**显式声明**（`DEFAULT_INDEXES`，长文本列不在里面）+ 键长上限**先于写盘**拒绝；没声明的列照样能 `scan_index`（退回全表扫，结果一样） |
> | 那句判据的第二句 `assert rows_after > 7` | 对"**从不查索引、永远全表扫**"的实现在**恒真**：它第一次扫也是 20 次取数，删掉（根本没用过的）索引文件之后再扫 20 行，`20 > 7` 成立——而那正是这条判据要挡的东西 | 拿**两次读数比**：`rows_after > rows_before`；再加一条"有索引时**恰好**只取命中的那 7 行" |
>
> 另外三处**计划没写、但一写就撞上**的裁定（都在这里一次说清）：
>
> 1. **`INDEX_ORDER` 不能照 `btree_file` 的默认 64**——真数据里最长的索引键是 **67** 字节
>    （`["answer", "<32 位 hex 的 author_id>", "<19 位 src_id>"]`），而 `order=64` 的上限只有
>    **51** 字节；取 `order=32` 时上限是 115 字节。
> 2. **`create()` 不能在已有库上重写 schema**：那会静默换掉整张表的列定义，而行段里躺着的
>    还是旧列的行。
> 3. **同一个身份写第二遍是"换掉"**（下掉旧行的索引项 + 记墓碑），不是"再插一条"——再插一条
>    的话按主键查会拿到**旧的那条**（索引里旧行排在前），"改过了"看起来没生效。

**Files:** `src/sentidb/multimodel.py`（新，先只做关系部分）、`tests/test_relational_engine.py`（新）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_relational_engine.py
"""关系模型的自研读写。

**这一条要证明的不是"能读能写"，是"索引真的被用上了"** —— 评审第 ①③ 条
（规划器 290 行只打印、B+ 树在 `src/` 下零调用方）就是"建了没有调用方"。
所以第一条判据就是**删掉索引文件，结果不变但取数动作变多**。

## 那条判据为什么必须是**两句**（G107：计划原文的后半句其实挡不住）

计划原文的第二句是 `assert rows_after > 7`。**一个 `scan_index` 从来不查索引、
永远全表扫的实现照样通过**：它第一次扫也是 20 次取数，`rows_before` 因此是 20，
删掉（根本没用过的）索引文件之后再扫 20 行，`20 > 7` 成立——前后两次结果也确实相同。
所以判据必须**拿两次读数比**：`rows_after > rows_before`，并且有索引时**恰好**只取
命中的那几行（`test_the_index_scan_reads_only_the_rows_in_range`）。
"""
import json

import pytest

from sentidb.identity import EntityKey
from sentidb.index import btree_file
from sentidb.multimodel import (DEFAULT_INDEXES, INDEX_ORDER, MAX_INDEX_KEY,
                                PK_COLUMN, MultiModelStore, _idx_key, _PAGE_HEADER_BYTES,
                                max_key_bytes)


@pytest.fixture
def store(tmp_path):
    s = MultiModelStore(tmp_path / "mm")
    s.create()
    # 20 条回答，voteup 各不相同，好按范围断言
    for i in range(20):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"body_text": f"正文 {i}", "voteup_count": i * 10})
    yield s
    s.close()


def test_get_finds_the_row_by_primary_key(store):
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"


def test_a_secondary_index_answers_a_range(store):
    got = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)]
    assert sorted(got) == [1005, 1006, 1007, 1008, 1009, 1010, 1011]


def test_deleting_the_index_file_changes_how_much_work_is_done_but_not_the_answer(store, tmp_path):
    """**这是"索引有调用方"的判据**（spec §11 原则 2）。

    删掉索引文件之后：
      - 结果必须**逐条相同**（索引是派生的，不是事实来源）
      - **取数动作必须变多**（说明它原来真的走了索引，而不是一直全表扫）

    两条缺一不可。只断言"结果相同"的话，一个从不建索引的实现照样通过——
    而那正是评审第 ③ 条的现状（B+ 树零调用方）。
    第二句**必须拿两次读数比**（两次都是**同一种操作**的增量），不能拿一个常数当界：
    计划原文的 `rows_after > 7` 对一个"永远全表扫"的实现是**恒真**的（见本文件开头）；
    也不能拿"第二次的增量"和"累计总数"比——那只是**数值巧合**（实测：有索引时
    `row_reads` 到这一刻是 7，于是 `20 > 7` 既像"变多了"又像"比 7 大"，而它与
    "有没有走索引"无关）。
    """
    at = store.row_reads
    before = sorted(k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120))
    reads_indexed = store.row_reads - at
    store.drop_indexes_for_test()            # 只删索引，不动行段
    at = store.row_reads
    after = sorted(k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120))
    reads_full = store.row_reads - at
    assert after == before, "索引是派生的：删了它结果不能变"
    assert reads_full > reads_indexed, (
        f"删了索引之后取了 {reads_full} 行、有索引时取了 {reads_indexed} 行——"
        f"两次一样多，说明它**本来就没走索引**")
    assert reads_full > 7, f"删了索引之后只读了 {reads_full} 行——说明它本来就没走索引"


def test_a_put_updates_every_index_on_that_table(store):
    """插一行，**它身上每一个索引都要被更新**。

    漏更新一个的实现：刚插的数据查得到（主键索引写了），
    但按二级索引查不到——而那看起来像"这条数据没有那个属性"。
    """
    store.put_row(EntityKey("answer", 2000),
                  {"body_text": "新来的", "voteup_count": 75})
    assert store.get_row(EntityKey("answer", 2000))["body_text"] == "新来的"
    hits = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 70, 80)]
    assert 2000 in hits, "主键索引写了但二级索引没写"


def test_reopening_the_store_keeps_everything(store, tmp_path):
    store.fsync()
    path = store.path
    store.close()
    again = MultiModelStore(path)
    assert again.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"
    again.close()


# ---------------------------------------------------------------- 索引真的被用上了

def test_the_index_scan_reads_only_the_rows_in_range(store):
    """有索引时，取数动作**恰好等于命中的行数**（不是"比全表少一点"）。

    这条是上一条判据的**前半句**：没有它，`rows_after > rows_before` 也可能是
    "两边都在全表扫、只是第二次多读了几行"。
    """
    at = store.row_reads
    hits = store.scan_index("answer", "voteup_count", 50, 120)
    assert len(hits) == 7
    assert store.row_reads - at == 7, (
        f"扫出 7 条却取了 {store.row_reads - at} 行——索引没有把范围收窄")


def test_get_row_reads_exactly_one_row_through_the_primary_key_index(store):
    """主键那条索引也得有调用方：按主键取一行只能是一次取数动作。

    没有它的话，"主键索引根本不维护、`get_row` 全表扫"的实现**查得照样对**，
    只是每次取一行读一整张表——而那正是"建了没有调用方"。
    """
    at = store.row_reads
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"
    assert store.row_reads - at == 1


def test_the_two_paths_return_the_same_rows_in_the_same_order(store):
    """两条路的返回**逐条相同，含顺序**（不只是集合相同）。"""
    before = store.scan_index("answer", "voteup_count", 50, 120)
    store.drop_indexes_for_test()
    after = store.scan_index("answer", "voteup_count", 50, 120)
    assert after == before
    assert [k.src_id for k, _ in before] == [1005, 1006, 1007, 1008, 1009, 1010, 1011]


def test_the_index_key_carries_the_entity_id_not_the_column_value(store):
    """取回来的 `EntityKey` 必须是**实体**，行也必须是**那一条**。

    计划原文用 `k[1]`（被扫的那一列的值）反推实体：扫数值列时它静默地把赞同数
    当回答 id 返回（`EntityKey("answer", 50)` 是合法的）。这一条把"键与行对得上"
    也一起钉住：错位的话下面这个整行比较会对不上。
    """
    assert store.scan_index("answer", "voteup_count", 50, 51) == [
        (EntityKey("answer", 1005),
         {"body_text": "正文 5", "voteup_count": 50, "src_id": 1005})]


def test_a_zero_count_is_indexed_too(store):
    """`0` 是值，不是"没有这个属性"（仓库规矩第 2 条：`is not None` 先于真假）。"""
    got = [(k.src_id, row["voteup_count"])
           for k, row in store.scan_index("answer", "voteup_count", 0, 1)]
    assert got == [(1000, 0)]
    # **后插的 0**：这时 voteup 的索引文件已经在了（前 19 条建好的），走的是 `put_row`
    # 那条路，**不会**再被"建索引时补老行"的 `_fill_index` 顺手补上。
    # 少了这一笔，"值为 0 时不进索引"的实现在本用例下**照样绿**（逃逸变异体 M20 实测）。
    store.put_row(EntityKey("answer", 2000), {"body_text": "零赞", "voteup_count": 0})
    got = [(k.src_id, row["voteup_count"])
           for k, row in store.scan_index("answer", "voteup_count", 0, 1)]
    assert got == [(1000, 0), (2000, 0)]


def test_replacing_a_row_does_not_grow_the_index(store):
    """换掉一行之后，索引**条目数不变**——旧项的索引项必须被下掉。

    没下掉的旧条目指向墓碑行：`scan_index` 只会跳过它（结果不变、取数次数也不变），
    但它永远不会被回收——**每换一行，索引就永久长一条**。这条读数
    （`index_entries`）是那件事唯一的可观测形式（逃逸变异体 M07 实测）。
    """
    before = store.index_entries("answer", PK_COLUMN) + store.index_entries("answer", "voteup_count")
    assert before == 40
    store.put_row(EntityKey("answer", 1005), {"body_text": "改过了", "voteup_count": 195})
    after = store.index_entries("answer", PK_COLUMN) + store.index_entries("answer", "voteup_count")
    assert after == before, f"换掉一行之后索引条目从 {before} 变成 {after}——旧项没下掉"
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "改过了"


# ---------------------------------------------------------------- 更新与重建

def test_putting_the_same_key_again_replaces_the_row(store):
    """同一个身份写第二遍是**换掉**，不是再插一条。

    再插一条的后果是静默的：按主键查拿到**旧的那条**（旧行在索引里排在前），
    而旧值那一列的索引项还留着——"改过了"看起来没生效。
    """
    store.put_row(EntityKey("answer", 1005), {"body_text": "改过了", "voteup_count": 195})
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "改过了"
    assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 60)] == [], (
        "旧值 50 的索引项还在——更新只写了新行，没下掉旧行的索引项")
    assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 195, 196)] == [1005]
    store.drop_indexes_for_test()
    full = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 0, 200)]
    assert full.count(1005) == 1, "全表扫看到两个 1005：旧行没有墓碑（也没下索引）"


def test_a_replaced_row_can_come_back_after_reopening_until_the_del_file_lands(store):
    """**边界**：墓碑只在进程内有效（G106 推论 2），所以下掉的旧行重开之后会回来。

    按主键索引查仍然拿到新行（索引里旧项已经删掉了），但"删掉索引文件后的全表扫"
    会看到两条。`<段名>.del` 接上来时这条用例要**主动改红**——它同时是墓碑持久化的
    验收位。
    """
    store.put_row(EntityKey("answer", 1005), {"body_text": "改过了", "voteup_count": 190})
    store.fsync()
    path = store.path
    store.close()
    again = MultiModelStore(path)
    try:
        assert again.get_row(EntityKey("answer", 1005))["body_text"] == "改过了"
        again.drop_indexes_for_test()
        seen = sorted(k.src_id for k, _ in again.scan_index("answer", "voteup_count", 0, 200))
        assert seen.count(1005) == 2, (
            "墓碑居然跨重开活下来了——那说明 `.del` 已经接上了，这条边界用例该改红了")
    finally:
        again.close()


def test_an_index_missing_on_disk_is_rebuilt_on_the_next_write(store):
    """索引文件**不在**时，写路径必须先把已有的行补进去，不能现建一棵空树。

    现建空树再放新条目的后果不是报错，是这棵索引**只有新行**——查出来少行。
    """
    store.close()
    (store.path / "idx-answer-voteup_count.btree").unlink()
    again = MultiModelStore(store.path)
    try:
        again.put_row(EntityKey("answer", 2000), {"body_text": "后来的", "voteup_count": 55})
        got = sorted(k.src_id for k, _ in again.scan_index("answer", "voteup_count", 50, 60))
        assert got == [1005, 2000], "索引里只有新写的那一行——老行没被补进去"
    finally:
        again.close()


def test_rebuild_indexes_restores_the_read_count_and_the_same_answers(store):
    """索引是派生的 ⇒ 它必须**能从行段重建出来**（spec §6 的 I-MODEL）。"""
    before = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)]
    store.drop_indexes_for_test()
    assert [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)] == before
    entries = store.rebuild_indexes()
    at = store.row_reads
    after = [k.src_id for k, _ in store.scan_index("answer", "voteup_count", 50, 120)]
    assert after == before
    assert store.row_reads - at == 7, "重建之后没走回索引（还是在全表扫）"
    # 20 条主键项 + 20 条 voteup_count 项；别的声明列这一批数据里没有值
    assert entries == 40, f"重建只写回 {entries} 条索引项"
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"


def test_a_column_without_an_index_still_answers_correctly(store):
    """没建索引的列照样能查——**退回全表扫**，结果一样，取数动作多。

    长文本列刻意不建索引：实测正文最长 38,087 字（≈114KB utf-8），拿它当索引键
    不是"慢"，是**页面溢出**（一页 4096 字节）。
    """
    assert not (store.path / "idx-answer-body_text.btree").is_file(), (
        "正文被建了索引——长文本当索引键会撑爆结点页，见 MAX_INDEX_KEY")
    at = store.row_reads
    got = [(k.src_id, row["body_text"])
           for k, row in store.scan_index("answer", "body_text", "正文 5", "正文 6")]
    assert got == [(1005, "正文 5")]
    assert store.row_reads - at == 20, (
        f"没索引的列应该全表扫：取了 {store.row_reads - at} 行（一共 20 行）")


# ---------------------------------------------------------------- 数据校验

def test_a_kind_without_a_row_projection_is_refused(store):
    """`follow` 只有图的投影（spec §3.2）——它不该被顺手建出一个空关系段。"""
    edge = EntityKey("follow", ("0" * 32, "1" * 32))
    with pytest.raises(ValueError, match="没有关系投影"):
        store.put_row(edge, {})
    with pytest.raises(ValueError, match="没有关系投影"):
        store.scan_index("follow", "src_id", 0, 1)
    with pytest.raises(ValueError, match="没有关系投影"):
        store.rows_in("follow")
    assert not (store.path / "follow.rows").exists(), "拒绝之前就把段文件建出来了"


def test_an_unknown_kind_or_column_is_refused_by_name(store):
    with pytest.raises(ValueError, match="没有这种实体"):
        store.scan_index("nosuchkind", "voteup_count", 0, 1)
    with pytest.raises(ValueError, match="没有 'nosuchcolumn' 这一列"):
        store.scan_index("answer", "nosuchcolumn", 0, 1)


def test_a_value_out_of_the_schema_is_refused(store):
    with pytest.raises(ValueError, match="没有这些列：typo_count"):
        store.put_row(EntityKey("answer", 3000), {"body_text": "x", "typo_count": 1})
    assert store.rows_in("answer") == 20, "校验没有先于写盘：行段落下了半条"


def test_a_negative_bool_or_float_value_is_refused_by_the_index(store):
    """进了索引的值只有两族：文本与非负整数。别的类型**当场报错**。

    负数不做的理由：保序编码要定宽补码，而"静默按字典序排"是计划原文那条错的重演
    （`"-5" > "-10"`）。
    """
    for bad, word in ((-5, "负数"), (True, "True/False"), (1.5, "float")):
        with pytest.raises(ValueError, match=word):
            store.put_row(EntityKey("answer", 3000), {"voteup_count": bad})
    assert store.rows_in("answer") == 20, "校验没有先于写盘：行段落下了半条"
    assert store.get_row(EntityKey("answer", 3000)) is None


def test_a_reversed_range_is_refused_instead_of_silently_returning_nothing(store):
    """端点反了**不报错**、只静默少行——那是 G105 推论 1 记下的那类错，这里挡在门口。"""
    with pytest.raises(ValueError, match="反了"):
        store.scan_index("answer", "voteup_count", 120, 50)


def test_range_endpoints_of_different_types_are_refused(store):
    with pytest.raises(ValueError, match="类型不一样"):
        store.scan_index("answer", "voteup_count", 50, "120")


def test_a_row_carries_its_own_identity(store):
    """行段是事实来源 ⇒ 每一行自带身份；载荷里的 `src_id` 与 key 不一致要当场报错。

    "静默以 key 为准"会把一次调用错误变成一个看不出来的数据错误。
    """
    assert store.get_row(EntityKey("answer", 1005))[PK_COLUMN] == 1005
    for wrong in (1006, "3001"):
        with pytest.raises(ValueError, match="不是同一个身份"):
            store.put_row(EntityKey("answer", 3000), {"src_id": wrong, "voteup_count": 1})
    # 归一之后**一致**的身份是允许的（`"3000"` 与 `3000` 是同一个 id）
    store.put_row(EntityKey("answer", 3000), {"src_id": "3000", "voteup_count": 1})
    assert store.get_row(EntityKey("answer", 3000))["voteup_count"] == 1


# ---------------------------------------------------------------- 索引键与页格式

def test_the_index_key_limit_is_derived_from_the_real_page_format():
    """`MAX_INDEX_KEY` 是**推导**出来的，不是经验值——所以把两边的数钉在一起。"""
    assert _PAGE_HEADER_BYTES == btree_file._PAGE_HEAD.size, (
        f"页头字节数变了（{btree_file._PAGE_HEAD.size}）：索引键上限的推导跟着失效")
    assert MAX_INDEX_KEY == max_key_bytes(INDEX_ORDER)
    assert MAX_INDEX_KEY == (
        btree_file.PAGE_SIZE - btree_file._PAGE_HEAD.size - INDEX_ORDER * (2 + 2 + 8)
    ) // INDEX_ORDER
    worst = 0
    for kind, columns in DEFAULT_INDEXES.items():
        for column in columns:
            value = "f" * 32 if column == "author_id" else 10 ** 18
            # `user` 的 id 空间是 hex（`CHAR(32)`），数字型 id 会被 identity 当场拒掉
            src = "f" * 32 if kind == "user" else 10 ** 18
            blob = json.dumps(list(_idx_key(value, EntityKey(kind, src))),
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            worst = max(worst, len(blob))
    assert worst <= MAX_INDEX_KEY, f"schema 自己就能造出 {worst} 字节的键，装不下"
    assert worst > max_key_bytes(64), (
        f"真数据里最长的索引键是 {worst} 字节，而 order=64 时上限是 "
        f"{max_key_bytes(64)}——**用 order=64 会在真实数据上进不去**")


def test_an_index_key_as_long_as_the_schema_allows_still_round_trips(tmp_path):
    """用真数据那么长的键（32 位 hex 的作者 + 19 位回答 id）跑 200 行。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    try:
        for i in range(200):
            store.put_row(EntityKey("answer", 10 ** 18 + i),
                          {"author_id": f"{i:032x}", "voteup_count": i})
        lo, hi = f"{100:032x}", f"{200:032x}"
        got = sorted(k.src_id for k, _ in store.scan_index("answer", "author_id", lo, hi))
        assert got == [10 ** 18 + i for i in range(100, 200)]
        store.close()
        again = MultiModelStore(store.path)
        try:
            assert again.get_row(EntityKey("answer", 10 ** 18 + 100))["author_id"] == lo
            assert sorted(k.src_id for k, _ in
                          again.scan_index("answer", "author_id", lo, hi)) == got
        finally:
            again.close()
    finally:
        store.close()


def test_a_key_too_long_for_a_page_is_refused_before_anything_is_written(tmp_path):
    """声明了一个长文本列做索引时：**拒绝**，而不是写到一半撞上"页面溢出"。"""
    store = MultiModelStore(tmp_path / "mm")
    store.create(indexes={"answer": ("body_text",)})
    try:
        with pytest.raises(ValueError, match="索引键"):
            store.put_row(EntityKey("answer", 1),
                          {"body_text": "长" * 3000, "voteup_count": 1})
        assert store.rows_in("answer") == 0, "校验没有先于写盘：行段落下了半条"
        assert store.get_row(EntityKey("answer", 1)) is None
        assert store.scan_index("answer", "body_text", "", "\uffff") == []
    finally:
        store.close()


# ---------------------------------------------------------------- 建库

def test_create_refuses_to_redefine_an_existing_store(store):
    """静默重写 schema.json = 换掉整张表的列定义，而行段里还是旧列的行。"""
    with pytest.raises(ValueError, match="已经建过"):
        store.create({"answer": ("src_id", "body_text")})
    assert store.get_row(EntityKey("answer", 1005))["body_text"] == "正文 5"


def test_a_directory_without_a_schema_is_not_silently_an_empty_store(tmp_path):
    store = MultiModelStore(tmp_path / "mm")
    try:
        with pytest.raises(FileNotFoundError, match="schema.json"):
            store.get_row(EntityKey("answer", 1005))
        with pytest.raises(FileNotFoundError, match="create"):
            store.scan_index("answer", "voteup_count", 0, 10)
        store.create()
        store.put_row(EntityKey("answer", 1005), {"voteup_count": 50})
        assert store.get_row(EntityKey("answer", 1005))["voteup_count"] == 50
    finally:
        store.close()
```

Run: `python -m pytest -q tests/test_relational_engine.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.multimodel'`

- [ ] **Step 2: 实现（骨架 + 索引维护）**

`MultiModelStore` 这一轮**只做关系投影**，图与统一提交在 Task 6/9 加。

```python
# src/sentidb/multimodel.py
"""多模型存储。**这一轮只做关系投影**，图与统一提交在 Task 6/9 加。

## 三条设计决定（计划原文，逐条都留下了实测）

1. **行段是事实来源，索引全是派生的。** 所以删掉索引文件，结果必须不变
   （`test_deleting_the_index_file_changes_how_much_work_is_done_but_not_the_answer`）。
   反过来写（索引里存行）会让"索引坏了"变成"数据丢了"。
2. **`row_reads` 是给判据用的计数器**，不是优化。它让"取数动作变多了"这件事
   可以被断言——否则"索引有没有被用"只能靠读代码猜。**一次 `_row_at` 算一次取数**。
3. **每个 kind 一张表 + 一组索引**，索引文件按 `idx-<表>-<列>.btree` 命名。
   一列一个文件（而不是一个大索引文件）：段的提交粒度就是文件，
   一列一个文件才能让"只重建某一列的索引"成为可能。

## 计划原文在这两处必红（G107）：身份与序

**（一）索引键的第二个元素是"被扫的那一列的值"，不是实体的 `src_id`。**
计划写的是 `_idx_key(值) = (kind, str(值))`，`scan_index` 再从 `k[1]` 反推实体。
后果**不报错**：扫数值列时它把**赞同数**当回答 id 返回（计划自己的用例会拿到
`[50…110]` 而不是 `[1005…1011]`，因为 `EntityKey("answer", "50")` 对 bigint 型 kind
是合法的）。修法：键是 `(kind, 值的保序形式, src_id 的保序形式)`，扫出来用第三个元素
拼回 `EntityKey`。

**（二）`_sort_key = str(值)` 的字典序不是数值序。** `"100" < "50"`，于是
`range((kind,"50"), (kind,"120"))` 在数字列上是一个**空区间**——而计划还说它
"必须与 `EntityKey.as_tuple()` 用同一套规则"。那句话对**身份**成立，对**列值**是错的：
`as_tuple()` 的字典序只需要一个全序（索引键的第二段自带 `src_id` 去重），
而范围查询的端点要比数值大小。修法：非负整数按**长度前缀 + 定长数字**编码
（`"1" → "0011"`、`"10" → "00210"`、`"100" → "003100"`，字典序恰好是数值序），
文本按原样。**负数当场报错**：定宽补码没做，而"静默按字典序排"是上面那条错的重演。

## 计划没写、但必须有的三处

1. **索引集合要显式声明**（`indexes=` / `DEFAULT_INDEXES`）。计划让 `put_row`
   给"每一个有值的列"建索引，而 `BTreeFile` 的键有上限：一页（4096 字节）在
   `order` 个键 + 各自 u64 值的约束下只能装 `max_key_bytes(order)` 字节的键。
   正文实测最长 38,087 字（≈114KB utf-8）——拿它当索引键不是"慢"，是**页面溢出**。
   所以长的文本列不声明为索引；`scan_index` 打到没索引的列时**退回全表扫**
   （结果一样，取数动作多）——这条路径有直接用例。
2. **索引文件被删掉之后，下一次写要把它重建出来**，不能现建一棵空树就往上放新行：
   那样这棵索引只有新行，**查出来少行而不报错**（`_index_for_write` 的"自愈"）。
   同样的道理给了 `rebuild_indexes()`：索引随时可以从行段重建（spec §6 的 I-MODEL）。
3. **每一行自带身份（载荷里第一个键就是 `src_id`）。** 不存它的话，"索引是派生的"
   这句话是空的——索引坏了根本重建不出来（全表扫也没法回答"这是哪个实体"）。
   调用方若在 `values` 里也给了 `src_id`，必须以 `key` 为准，**不一致当场报错**。

## 一条已知边界（如实写下）

行段的墓碑只在**本进程内**有效（`RowSegment` 的 `_tombstones` 是内存集合，
`<段名>.del` 还没接上，见 G106 推论 2）。所以"同一个 key 写第二遍"下掉的旧行，
**重开之后会回来**：按主键索引查仍然拿到新行（索引里的旧项已经删掉了），
而"删掉索引文件后的全表扫"会看到两条。这条边界由
`test_a_replaced_row_can_come_back_after_reopening_until_the_del_file_lands` 钉住，
等 `.del` 接上来时那条用例要**主动改红**。
"""
from __future__ import annotations

import json
from pathlib import Path

from sentidb.identity import EntityKey, _coerce_kind
from sentidb.index.btree_file import PAGE_SIZE, BTreeFile
from sentidb.storage.row_segment import RowSegment

#: 主键那一列的名字。**它无条件维护**，不在 `indexes` 里声明（它就是身份本身）。
PK_COLUMN = "src_id"

#: 索引树的 order。**不是拍脑袋**：`btree_file` 的叶子页格式是
#: `17 字节页头 + order × ([u16 键长] + 键 + [u16 值数]) + order × u64 值 ≤ 4096`，
#: 所以 order 越大，能装的键越短。实测 schema 里最长的索引键是
#: `["answer", "<32 位 hex 的 author_id>", "<19 位 src_id>"]` = 67 字节——
#: `order=64` 时上限只有 51 字节，**真实数据一进来就当场报错**；`order=32` 时上限 115 字节。
#: 由 `test_the_index_key_limit_is_derived_from_the_real_page_format` 与
#: `test_an_index_key_as_long_as_the_schema_allows_still_round_trips` 钉住。
INDEX_ORDER = 32

#: 页头字节数（`btree_file` 里 `kind u8 + n u32 + next_page u64 + n_vals u32`）。
#: 写在这里是为了**不用 import 私有名**；测试里断言它与真实页头一致，页格式改了会红。
_PAGE_HEADER_BYTES = 17


def max_key_bytes(order: int) -> int:
    """`order` 个键（各带 u16 键长与 u16 值数）加 u64 值要塞进一页，键最长多少字节。

    **这是"索引键会不会撑爆结点页"的判据**，不是经验值：`btree_file._write_page`
    在写盘时才发现溢出，而那时一半的写已经发生了。
    """
    return (PAGE_SIZE - _PAGE_HEADER_BYTES - order * (2 + 2 + 8)) // order


#: 默认 order 下的一页能装的最长键。
MAX_INDEX_KEY = max_key_bytes(INDEX_ORDER)


#: 七张表里"有行形态"的那五张（`follows` 只有图的投影，见 spec §3.2）。
DEFAULT_SCHEMA: dict[str, tuple[str, ...]] = {
    "user": ("src_id", "name", "headline", "follower_count", "answer_count"),
    "question": ("src_id", "title", "created_at"),
    "answer": ("src_id", "author_id", "question_id", "body_text",
               "voteup_count", "comment_count", "created_at"),
    "article": ("src_id", "author_id", "title", "excerpt", "like_count"),
    "pin": ("src_id", "author_id", "body_text", "like_count"),
}

#: 默认给哪些列建索引。**长文本列刻意不在里面**（见模块文档"计划没写"第 1 条）：
#: 拿正文当键会撑爆结点页。没声明的列照样能 `scan_index`——退回全表扫，结果一样。
DEFAULT_INDEXES: dict[str, tuple[str, ...]] = {
    "user": ("follower_count", "answer_count"),
    "question": ("created_at",),
    "answer": ("author_id", "question_id", "voteup_count", "comment_count", "created_at"),
    "article": ("author_id", "like_count"),
    "pin": ("author_id", "like_count"),
}


def _family_of(value, *, where: str) -> str:
    """值属于哪一族：`"text"` / `"int"`。**`None`、`bool`、别的类型一律当场报错。**

    `None` 先判（仓库规矩第 2 条）：`None` 不进索引，而它**不是**"排在最前面"的值。
    `bool` 单独挡：`isinstance(True, int)` 为真，静默当 0/1 会让布尔列与整数列
    共用一套键而看不出来（与 `identity` / `row_segment` / `BTreeFile` 同一条裁定）。
    """
    if value is None:
        raise ValueError(f"{where} 不能是 None（None 不进索引，也不是一个排在最前面的值）")
    if isinstance(value, bool):
        raise ValueError(
            f"{where} 是 True/False；bool 是 int 的子类，静默当 0/1 会让布尔列与整数列"
            f"用同一套索引键而看不出来——要索引它请显式写 0/1")
    if isinstance(value, str):
        return "text"
    if isinstance(value, int):
        return "int"
    raise ValueError(
        f"{where} 的类型 {type(value).__name__} 不能进索引（只认 str 与非负 int）：{value!r}")


def _sort_key(value, *, where: str = "索引值") -> str:
    """索引键里"值"那一段的**保序**字符串形式。

    - 文本 → 原样（字典序就是文本的序）
    - 非负整数 → `f"{位数:03d}{十进制数字}"`：先比位数再比数字，**字典序恰好是数值序**
      （`"9" → "0019"` < `"10" → "00210"` < `"100" → "003100"`）
    - 负数 → 当场报错。定宽补码没做，而"静默按字典序排"正是计划原文那条错的重演。
    """
    family = _family_of(value, where=where)
    if family == "text":
        return value
    if value < 0:
        raise ValueError(
            f"{where} 是负数 {value}；本轮索引列都是计数与时间戳（非负）——负数的保序编码"
            f"要定宽补码，没做，所以遇到它当场报错：**静默按字典序排会给出一个看不出错的错序**")
    digits = str(value)
    if len(digits) > 999:
        raise ValueError(f"{where} 有 {len(digits)} 位十进制数字，超过 999 位（位数前缀装不下）")
    return f"{len(digits):03d}{digits}"


def _id_part(src_id) -> str:
    """索引键的第三段：`src_id` 的**可逆**字符串形式。

    与第二段（`_sort_key`）**刻意不同**：那一段是保序编码（`1005 → "0041005"`），
    **反推不回 id**；这一段要在扫出来之后原样拼回 `EntityKey`，所以它就是 `str(src_id)`
    ——bigint 与 hex 两种 id 空间下 `str` 都是原样可逆的（`EntityKey(kind, str)` 会
    归一回去）。它只负责同一个列值下的次序（全序即可，不参与范围语义）。
    """
    return str(src_id)


def _idx_key(value, key: EntityKey, *, where: str = "索引键") -> tuple:
    """B+ 树里的一条索引键：`(kind, 值的保序形式, src_id)`。

    **第三个元素必须是 `src_id`**（计划原文只有前两个，见模块文档）：
    没有它，`scan_index` 只能从"被扫的那一列的值"反推实体，扫数值列时会**静默**
    把赞同数当回答 id 返回。
    """
    return (key.kind,
            _sort_key(value, where=f"{where}的值"),
            _id_part(key.src_id))


class MultiModelStore:
    """关系投影：一个 kind 一张行段 + 每列一个 B+ 树索引。

    `__init__` **不要求库已经建好**：目录里没有 schema.json 这个文件就是一个"还没 create 的
    空目录"，此时任何需要 schema 的动作都会**当场报错**（不是静默当成空库）。
    计划原文把 `_load()` 无条件放进 `__init__`，于是它自己的夹具
    （先构造、再 `create()`）在第一行就红——见 G107。
    """

    def __init__(self, path, *, order: int = INDEX_ORDER) -> None:
        if isinstance(order, bool) or not isinstance(order, int):
            raise ValueError(f"order 必须是整数，收到 {type(order).__name__}：{order!r}")
        if order < 3:
            raise ValueError(f"order 至少为 3，收到 {order!r}（再小就不是树了）")
        self.order = order
        #: 这个 order 下一页能装的最长键（`max_key_bytes` 的推导见那个函数）。
        self.key_limit = max_key_bytes(order)
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        #: 取数动作的计数（一次 `_row_at` 加一）。**给判据用的，不是优化**。
        self.row_reads = 0
        self._rows: dict[str, RowSegment] = {}
        self._index: dict[tuple[str, str], BTreeFile] = {}
        self._columns: dict[str, tuple[str, ...]] = {}
        self._indexed: dict[str, tuple[str, ...]] = {}
        meta = self.path / "schema.json"
        if meta.is_file():
            self._load(meta)

    # ------------------------------------------------------------ 生命周期

    def create(self, schema: dict[str, tuple[str, ...]] | None = None,
               indexes: dict[str, tuple[str, ...]] | None = None) -> None:
        """建库。`schema` 是 `kind → 列元组`，不给就用实测的那五张表；
        `indexes` 是 `kind → 要建索引的列`，不给就用 `DEFAULT_INDEXES`
        （**给了自定义 `schema` 时默认一个二级索引都不建**：`DEFAULT_INDEXES` 是照着
        默认 schema 写的，硬套过去会对着另一套表声明索引）。

        **已经建过的库不许再 create**：静默重写 schema.json 会把"这张表有哪些列"
        换成另一套，而行段里躺着的还是旧列的行——那种不一致只在读某一列时才现形。
        """
        columns = {kind: tuple(cols) for kind, cols in (schema or DEFAULT_SCHEMA).items()}
        if indexes is None:
            # `DEFAULT_INDEXES` 是**照着默认 schema 写的**，硬套到自定义 schema 上会对着
            # 别的表声明索引（当场报"schema 里没有这张表"，而调用方只是想换个列集）。
            declared = {} if schema is not None else dict(DEFAULT_INDEXES)
        else:
            declared = {kind: tuple(cols) for kind, cols in indexes.items()}
        for kind, cols in columns.items():
            if PK_COLUMN not in cols:
                raise ValueError(
                    f"{kind} 的列里没有 {PK_COLUMN!r}——身份就是主键，行段里每一行都要带着它"
                    f"（否则索引坏了重建不出来）；收到：{cols}")
        for kind, cols in declared.items():
            if kind not in columns:
                raise ValueError(f"给 {kind!r} 声明了索引，但 schema 里没有这张表")
            for column in cols:
                if column not in columns[kind]:
                    raise ValueError(f"{kind} 没有 {column!r} 这一列，不能给它建索引")
                if column == PK_COLUMN:
                    raise ValueError(
                        f"{PK_COLUMN} 是主键索引，**无条件维护**，不用（也不该）声明")
        meta = self.path / "schema.json"
        if meta.is_file():
            raise ValueError(
                f"这个库已经建过了（{meta} 在）：create 会静默换掉整张表的列定义，"
                f"而行段里躺着的还是旧列的行——要重建请先自己删掉 schema.json 与段文件")
        meta.write_text(
            json.dumps({"columns": {k: list(v) for k, v in columns.items()},
                        "indexed": {k: list(v) for k, v in declared.items()}},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        self._columns = columns
        self._indexed = declared

    def _load(self, meta: Path) -> None:
        payload = json.loads(meta.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or "columns" not in payload:
            raise ValueError(
                f"schema.json 的形状不认识（没有 columns 这一段）：{meta}——"
                f"它应该是一个多模型库的元信息，不是别的 JSON")
        self._columns = {k: tuple(v) for k, v in payload["columns"].items()}
        self._indexed = {k: tuple(v) for k, v in payload.get("indexed", {}).items()}

    def rows_in(self, kind) -> int:
        """这个 kind 的行段总行数（**含已墓碑的行**——墓碑不改变行号空间）。"""
        name = _coerce_kind(kind).value
        self._columns_of(name)                 # 没有行形态的 kind 不该被顺手建出一个空段
        return len(self._rows_of(name))

    def _columns_of(self, kind: str) -> tuple[str, ...]:
        """这张表的列。**库没建 / 没有这种实体 / 它没有行形态**三种都当场报错。"""
        if not self._columns:
            raise FileNotFoundError(
                f"不是多模型库（缺 schema.json）：{self.path}——建库要显式调 create()")
        try:
            return self._columns[kind]
        except KeyError:
            raise ValueError(
                f"{kind} 没有关系投影（`DEFAULT_SCHEMA` 里没有它）；有行形态的是："
                f"{', '.join(self._columns)}") from None

    def _declared_indexes(self, kind: str) -> tuple[str, ...]:
        return self._indexed.get(kind, ())

    def _rows_of(self, kind: str) -> RowSegment:
        if kind not in self._rows:
            p = self.path / f"{kind}.rows"
            self._rows[kind] = RowSegment(p, create=not p.exists())
        return self._rows[kind]

    # ------------------------------------------------------------ 索引文件的进出

    def _index_path(self, kind: str, column: str) -> Path:
        return self.path / f"idx-{kind}-{column}.btree"

    def _index_if_present(self, kind: str, column: str) -> BTreeFile | None:
        """**读路径**：有就打开，没有就返回 `None`（读路径绝不"顺手建一棵空树"）。

        建一棵空树的后果不是报错，是"查出来少行"——空索引看起来就像"这一列没有值"。
        """
        key = (kind, column)
        idx = self._index.get(key)
        if idx is not None:
            return idx
        p = self._index_path(kind, column)
        if not p.is_file():
            return None
        idx = BTreeFile(p, order=self.order, create=False)
        self._index[key] = idx
        return idx

    def _index_for_write(self, kind: str, column: str) -> BTreeFile:
        """**写路径**：现建索引树之前，先把**已有的行**补进去（自愈）。

        没有这一步：索引文件被删掉（或者上一次写到一半失败）之后，`put_row` 会现建一棵
        空树、只放新条目——于是这棵索引**只有新行，查出来少行而且不报错**。
        """
        key = (kind, column)
        idx = self._index.get(key)
        if idx is not None:
            return idx
        p = self._index_path(kind, column)
        if p.is_file():
            idx = BTreeFile(p, order=self.order, create=False)
        else:
            idx = BTreeFile(p, order=self.order, create=True)
            try:
                self._fill_index(kind, column, idx)
            except BaseException:
                # 补不完就**不留半棵索引**（与"失败追加不留半截行"同一条裁定）
                idx.close()
                p.unlink(missing_ok=True)
                raise
        self._index[key] = idx
        return idx

    def _fill_index(self, kind: str, column: str, idx: BTreeFile) -> int:
        """把行段里**已有的行**补进 `idx`（索引是派生的，随时可从行段重建）。"""
        count = 0
        seg = self._rows_of(kind)
        for row_id in range(len(seg)):
            row = self._row_at(kind, row_id)
            if not row:                      # 墓碑行（或者根本没有这一行）
                continue
            value = row.get(column)
            if value is None:
                continue
            key = EntityKey(kind, row[PK_COLUMN])
            idx.put(self._checked(_idx_key(value, key),
                                 where=f"行 {row_id} 的 {kind}.{column}"), row_id)
            count += 1
        return count

    def _checked(self, index_key: tuple, *, where: str) -> tuple:
        """键长校验：**先于任何写入**。撑爆结点页是写盘时才发现的，那时一半的写已经发生。"""
        length = len(json.dumps(list(index_key), ensure_ascii=False,
                                separators=(",", ":")).encode("utf-8"))
        if length > self.key_limit:
            raise ValueError(
                f"{where} 的索引键有 {length} 字节，超过 order={self.order} 时的上限 "
                f"{self.key_limit}（一页 {PAGE_SIZE} 字节装不下这么长的键）。"
                f"这一列太长了，不该建索引——长文本请先做前缀/哈希列")
        return index_key

    def _index_entries(self, key: EntityKey, row: dict) -> list[tuple[str, tuple]]:
        """这一行要写进哪些索引（**主键 + 声明过的列**），并在这里把键长全验一遍。"""
        out: list[tuple[str, tuple]] = []
        for column in (PK_COLUMN,) + self._declared_indexes(key.kind):
            value = row.get(column)
            if value is None:                # `is not None` 先于"真假"：0 与 "" 都要进索引
                continue
            index_key = _idx_key(value, key, where=f"{key.kind}.{column}")
            out.append((column, self._checked(index_key, where=f"{key.kind}.{column}")))
        return out

    # ------------------------------------------------------------ 写

    def put_row(self, key: EntityKey, values: dict) -> int:
        """插一行，**并更新它身上每一个索引**。返回新行的行号。

        漏更新某一个索引的后果不是报错，是"刚插的数据按那一列查不到"——
        看起来像那条数据没有那个属性。

        **同一个身份写第二遍是"换掉"**（下掉旧行的索引项并记墓碑），不是"再插一条"：
        再插一条的话，按主键查会拿到**旧的那条**（索引里旧行排在前），而新数据看起来
        没生效——一个静默的错答案。
        """
        if key is None:
            raise ValueError("put_row 的 key 不能是 None（没有身份的行走不进这张表）")
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"put_row 的 key 必须是 EntityKey（身份由 `identity` 归一），"
                f"收到 {type(key).__name__}：{key!r}")
        if values is None:
            raise ValueError("put_row 的 values 不能是 None（要写空行请写 {}）")
        if not isinstance(values, dict):
            raise ValueError(
                f"put_row 的 values 必须是 dict，收到 {type(values).__name__}：{values!r}")

        columns = self._columns_of(key.kind)
        row = self._row_payload(key, values, columns)
        entries = self._index_entries(key, row)       # 校验全部先于写盘
        old_ids = self._row_ids_of(key)               # 旧的同一个身份（0 或 1 条）
        for old in old_ids:
            self._unindex_row(key, old)
            self._rows_of(key.kind).tombstone(old)
        handles = [(column, self._index_for_write(key.kind, column), index_key)
                   for column, index_key in entries]
        row_id = self._rows_of(key.kind).append(
            json.dumps(row, ensure_ascii=False).encode("utf-8"))
        for _column, idx, index_key in handles:
            idx.put(index_key, row_id)
        return row_id

    def _row_payload(self, key: EntityKey, values: dict, columns: tuple[str, ...]) -> dict:
        """要落进行段的载荷：调用方的值 **+ 身份**（身份是行段自己的一部分）。"""
        unknown = [name for name in values if name not in columns]
        if unknown:
            raise ValueError(
                f"{key.kind} 没有这些列：{', '.join(sorted(unknown))}——"
                f"它的列是：{', '.join(columns)}。静默收下的后果是这条数据按那一列查不到，"
                f"看起来像它没有那个属性")
        row = dict(values)
        if PK_COLUMN in row:
            given = EntityKey(key.kind, row[PK_COLUMN])
            if given.src_id != key.src_id:
                raise ValueError(
                    f"values 里的 {PK_COLUMN}={row[PK_COLUMN]!r} 与 key 的 {key.src_id!r} "
                    f"不是同一个身份——一条行段记录只能有**一个**身份")
        row[PK_COLUMN] = key.src_id
        return row

    def _row_ids_of(self, key: EntityKey) -> list[int]:
        """这个身份现在落在哪些行号上。有主键索引就查它，没有就**全表扫**。"""
        idx = self._index_if_present(key.kind, PK_COLUMN)
        if idx is None:
            out = []
            seg = self._rows_of(key.kind)
            for row_id in range(len(seg)):
                row = self._row_at(key.kind, row_id)
                if row and row.get(PK_COLUMN) == key.src_id:
                    out.append(row_id)
            return out
        return idx.get(_idx_key(key.src_id, key))

    def _unindex_row(self, key: EntityKey, row_id: int) -> None:
        """把 `row_id` 这一行从它身上的**每一个**索引里下掉（更新时用）。"""
        row = self._row_at(key.kind, row_id)
        if not row:
            return
        for column in (PK_COLUMN,) + self._declared_indexes(key.kind):
            value = row.get(column)
            if value is None:
                continue
            idx = self._index_if_present(key.kind, column)
            if idx is None:
                continue
            idx.delete(_idx_key(value, key), row_id)

    def drop_indexes_for_test(self) -> None:
        """**只为判据存在**：关掉并删掉所有索引文件（行段一个字节都不动）。

        名字里带 `for_test` 是刻意的——它是一个测试钩子，不是一个 API。
        删完之后读仍然正确（退回全表扫），下一次写会把索引**重建出来**。
        """
        for idx in self._index.values():
            idx.close()
        self._index.clear()
        for p in sorted(self.path.glob("idx-*.btree")):
            p.unlink()

    def index_entries(self, kind, column: str) -> int:
        """这一列索引里的**条目数**（读数，不是事实来源）。没有这棵索引 ⇒ 0。

        它是"更新时**有没有把旧项的索引项下掉**"唯一的可观测形式：指向墓碑行的旧条目
        读路径只能跳过它（`scan_index` 里那句 `if not row: continue`），谁也不会再回收
        ——于是"没下掉"既不改结果、也不改取数次数，只让索引**每换一行就长一条**。
        """
        name = _coerce_kind(kind).value
        self._columns_of(name)
        idx = self._index_if_present(name, column)
        return idx.stats()["entries"] if idx is not None else 0

    def rebuild_indexes(self) -> int:
        """从行段把**全部声明过的索引**重建出来，返回写进去的条目数。

        索引是可从事实来源重建的派生结构（spec §6 的 I-MODEL）——这条是它的可观测形式。
        """
        for idx in self._index.values():
            idx.close()
        self._index.clear()
        for p in sorted(self.path.glob("idx-*.btree")):
            p.unlink()
        entries = 0
        for kind in self._columns:
            for column in (PK_COLUMN,) + self._declared_indexes(kind):
                idx = self._index_for_write(kind, column)
                entries += idx.stats()["entries"]
        return entries

    # ------------------------------------------------------------ 读

    def get_row(self, key: EntityKey) -> dict | None:
        """按主键取一行（**走主键索引**）；没有这一行、或那一行已墓碑 ⇒ `None`。"""
        if key is None:
            raise ValueError("get_row 的 key 不能是 None")
        if not isinstance(key, EntityKey):
            raise ValueError(
                f"get_row 的 key 必须是 EntityKey，收到 {type(key).__name__}：{key!r}")
        self._columns_of(key.kind)
        for row_id in reversed(self._row_ids_of(key)):
            row = self._row_at(key.kind, row_id)
            if row:
                return row
        return None

    def scan_index(self, kind, column: str, low, high) -> list:
        """在 `column` 上按 `[low, high)` 扫，返回 `[(EntityKey, 行), …]`。

        **有索引就走索引，没有就全表扫**——两条路的返回必须**逐条相同**（含顺序），
        差别只在 `row_reads` 上。这就是"索引是派生的"这句话的全部内容。
        """
        name = _coerce_kind(kind).value
        columns = self._columns_of(name)
        if column not in columns:
            raise ValueError(
                f"{name} 没有 {column!r} 这一列；它的列是：{', '.join(columns)}")
        where = f"{name}.{column} 的范围端点"
        if _family_of(low, where=f"{where}（下界）") != _family_of(high, where=f"{where}（上界）"):
            raise ValueError(
                f"{where}的类型不一样：下界 {type(low).__name__}、上界 "
                f"{type(high).__name__}——一个 int 与一个 str 之间没有有意义的区间")
        low_key = _sort_key(low, where=f"{where}（下界）")
        high_key = _sort_key(high, where=f"{where}（上界）")
        if low_key > high_key:
            # G105 推论 1 的现场：端点反了**不报错**，只静默少行（甚至一条都没有）
            raise ValueError(
                f"{where}反了：下界 {low!r} 排在 {high!r} 后面——`[low, high)` 会是一个"
                f"空区间，而空结果看起来像'这一列没有这些值'")
        idx = self._index_if_present(name, column)
        if idx is None:
            return self._scan_all(name, column, low_key, high_key)
        out = []
        for index_key, row_id in idx.range((name, low_key), (name, high_key)):
            row = self._row_at(name, row_id)
            if not row:                      # 指向墓碑行的索引项：它不该再出现
                continue
            out.append((EntityKey(name, index_key[2]), row))
        return out

    def _scan_all(self, name: str, column: str, low_key: str, high_key: str) -> list:
        """没有索引时的全表扫。**按索引序排**，好让两条路的结果逐条对得上。"""
        seg = self._rows_of(name)
        found = []
        for row_id in range(len(seg)):
            row = self._row_at(name, row_id)
            if not row:
                continue
            value = row.get(column)
            if value is None:
                continue
            sort_key = _sort_key(value, where=f"{name}.{column}")
            if low_key <= sort_key < high_key:
                found.append((sort_key, _id_part(row[PK_COLUMN]), row))
        found.sort(key=lambda item: (item[0], item[1]))
        return [(EntityKey(name, row[PK_COLUMN]), row) for _key, _src, row in found]

    def _row_at(self, kind: str, row_id: int) -> dict:
        """读一行。**一次调用算一次取数动作**（`row_reads` 的判据就在这里）。

        墓碑行返回 `{}`（不是抛错）：索引里可能还有指向它的旧项，那是一种"删过了"，
        不是"文件坏了"。调用方一律用 `if not row` 判它。
        """
        self.row_reads += 1
        blob = self._rows_of(kind).read(row_id)
        return json.loads(blob.decode("utf-8")) if blob else {}

    # ------------------------------------------------------------ 提交

    def fsync(self) -> None:
        for seg in self._rows.values():
            seg.fsync()
        for idx in self._index.values():
            idx.fsync()

    def close(self) -> None:
        """落盘后关闭（幂等：段与树各自的 close 都是幂等的）。"""
        for seg in self._rows.values():
            seg.close()
        for idx in self._index.values():
            idx.close()
```

> **实施提示（已照做）**：`get_row` 依赖一个叫 `src_id` 的**主键索引**——而 `src_id` 不在
> `DEFAULT_INDEXES` 的各列里（它就是主键本身）。**主键索引无条件维护**（不看 `values` 里有没有
> 这一列），它同时是索引键第三段（`.src_id`）的来源。它必须有**直接用例**：按主键取一行只允许
> **一次**取数动作（`test_get_row_reads_exactly_one_row_through_the_primary_key_index`）——
> 没有它的话，"主键索引根本不维护、`get_row` 退回全表扫"的实现**查得照样对**，只是每次读一行
> 都要读一整张表，而那正是"建了没有调用方"（spec §11 原则 2）。

- [ ] **Step 3-5: 跑测试、变异、提交**

| 变异 | 该被哪条用例杀 | 实测 |
|---|---|---|
| `put_row` 只维护主键索引，跳过二级索引 | `test_a_put_updates_every_index_on_that_table` | **杀**（另有两条读数用例也红） |
| `scan_index` 改成全表扫（不用索引） | 前半句照样过；**计划原来指望的后半句 `rows_after > 7` 也是恒真的**（实测该变异体下"第二次的增量"= 20，而 7 是个与"有没有走索引"无关的常数）。改对判据之后才杀 | **杀**（改对判据后：`test_deleting_the_index_file…` + `test_the_index_scan_reads_only_the_rows_in_range`） |
| `_sort_key` 与 `EntityKey.as_tuple` 不一致（照抄 `str(值)`） | `test_a_secondary_index_answers_a_range` | **杀**：实测字典序下 `[50, 120)` 命中的是**空集**（0 条），保序编码下是 7 条（50…110） |
| 索引键不带 `src_id`（照抄 `k[1]` 反推实体） | 同上的那条 + `test_the_index_key_carries_the_entity_id_not_the_column_value` | **杀** |
| **其余 22 条变异体**（更新/墓碑/自愈重建/键长上限/`INDEX_ORDER`/`0` 与 `True` 的进索引规则/`create` 重写 schema/载荷身份不一致/`__init__` 无条件 `_load()`……） | 逐条见 `scripts/mutation_line5_task5_multimodel.py` 的表 | **25 条全杀、2 条反向 canary 存活**；其中两条**第一轮逃逸**（更新不下旧索引项 / 值为 0 不进索引），补了那条读数用例与"后插的 0"之后才杀 |

```bash
git add src/sentidb/multimodel.py tests/test_relational_engine.py
git commit -m "feat(multimodel): 关系模型的自研读写 + 索引维护（索引是派生的，删了结果不变）"
```

---

## Task 6: 图段与双向 CSR

> **spec 裁定承接**：§3.4（**派生边 vs 独立边**——`follows` 是唯一一种有独立身份的边，
> 所以「边是一等实体只存一份」这句话说的是它，不是「所有边都一等」）。

> ## ⚠️ 本节下面的样例代码有**四处会静默做错事**（已实施完毕并**就地改正**，见 **G109**）
>
> 这一节是计划**动工前**写的；下面 Step 1/Step 2 的代码块现在**就是仓库里那份**（逐字同源）。
> 改写的原因逐条在 G109 里，这里只留四处最要紧的（前两处会**静默**给错答案）：
>
> | 计划原文写的 | 为什么错 | 真实做法 |
> |---|---|---|
> | 判据 3 只有"删了再建、答案相同" | 对**从不建也不读 CSR** 的实现恒真：实测把实现改成"查询恒扫边段 + `rebuild_csr`/`drop_csr_for_test` 都是空操作"，**计划那 5 条用例 5 passed**（证据脚本在 G109 里） | 判据 3 拆成三句：答案不变 + 取数动作变多（`edge_reads`/`csr_fallbacks`）+ 读路径不留新文件；再加"封存时确实写了两份、查询确实读了它们"（`csr_lookups`） |
> | CSR 存的是**邻居 id** | spec §5.3 写的是"按 src/dst 排序的**边号** + 偏移数组"。邻居 id 丢掉 `kind`，而计划给这条配的变异（`sorted(set(...))` 丢重复邻居）在这个夹具下**杀不掉**——夹具里没有重复邻居，`set()` 前后逐字节相同 | CSR 存**边号**，于是"这一条目指向哪条边、什么 kind"可以逐条对拍 |
> | CSR 构造里"邻居数组装全部条目、offsets 只数声明过的节点" | 条目引用的节点不在 `node_ids` 里时，那条边**静默**从邻接里消失（边段里还在，谁都查不到） | 构造时**当场报错** |
> | `edge_count` 只说了"等于去重后的边数"，没说这个数从哪来 | 从内存集合数的实现在盘上真写了两份时**照样报对** | 从**文件大小**算（`st_size // 17`），并有"绕过对象往文件尾加一条记录"的用例钉它 |
>
> 另外五处**计划没写、但一写就撞上**的裁定也都在 G109 里：`add_edge` 的幂等（真数据 `follows`
> 的主键就是 `(follower_id, followee_id)`）、定长记录的"大小必须是 17 的整数倍"这个廉价判据、
> 封存之后不许再加边（含重开之后的判据是"盘上有派生结构"）、`.edges`/`.out`/`.in` 三个后缀
> 只从 `segment_kind` 取一次、以及"`EntityKey` → 整数节点号"那张映射表**在计划里没有归属**。

**Files:** `src/sentidb/storage/graph_segment.py`、`src/sentidb/storage/csr.py`（新）、`tests/test_graph_segment.py`（新）

边是**一等实体，只存一份**（spec §4.4）；`out` / `in` 两套 CSR 是**指向它的索引**，**封存时构建**。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_graph_segment.py
"""图段：边只存一份，两个方向的邻接是**封存时构建的派生索引**。

**三条判据，每条都对着一个具体的错法**：

1. 一条边**只出现一次** —— 错法是把边存两份（出、入各一份），于是"边数"翻倍，
   而**查询结果全对**，只有存储涨了一倍。
2. 两个方向**都能查，且互相反着** —— 错法是把 in 和 out 建成同一份（或者入邻接按
   `src` 而不是 `dst` 做键），结果表现为"某些节点少几条边"，一条错都不报。
3. CSR 是**派生的** —— 删掉能从边段重建，且逐条相同。

计划 Task 6 Step 1 的样例有五条，其中三条是好的，两处不够（已就地改正，见计划的 G109）：

- 判据 3 只断"删了再建、答案相同"：一个**从不建也不读 CSR、每次都扫边段**的实现
  每一句都过（`drop_csr_for_test` 可以是个空操作、`rebuild_csr` 也可以是）。
  这里补了 `edge_reads` / `csr_lookups` / `csr_fallbacks` 三个读数与"删掉之后盘上
  不许再多出文件"，并把"重建出来的字节 == 封存那份"也钉上。
- `test_the_csr_matches_the_edge_segment_row_by_row` 在计划里只查了 `edge_set`
  （内存里的端点对），于是"CSR 里到底存了什么"没被真正对拍。这里直接解盘上的
  `.out` / `.in`，与边段逐条对。

另外计划 Step 3-5 的变异表里那一行"CSR 的 offsets 用 `sorted(set(...))` 丢掉重复邻居"
**杀不掉**：计划夹具里的邻居没有重复，`set()` 前后逐字节相同（等价变异）。本文件里
CSR 存的是**边号**（spec §5.3），边号本来就不重复——那行变异因此连目标都不存在了，
这一点写在 G109 里。
"""
import struct

import pytest

from sentidb.storage.csr import CSR
from sentidb.storage.graph_segment import RECORD, RECORD_BYTES, GraphSegment

#: 计划样例的小图：0→1, 0→2, 1→2, 2→0（有环）
EDGES = [(0, 1), (0, 2), (1, 2), (2, 0)]

#: 真数据里最长的那类 id（赞同数最高的回答，19 位；比 i32 大得多）。
BIG_ID = 2077887321098265864


@pytest.fixture
def g(tmp_path):
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b, kind=0)
    s.seal()
    yield s
    s.close()


@pytest.fixture
def raw(tmp_path):
    """**没封存**的边段（还没有 CSR）：写路径与"没有派生结构时怎么办"的用例要它。"""
    s = GraphSegment(tmp_path / "raw.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b, kind=0)
    yield s
    s.close()


# ================================================================ 判据 1：一条边只存一次

def test_each_edge_is_stored_exactly_once(g):
    """边数 == 去重后的边数。**存两份的实现会让这个数变成 8。**

    注意这条断的是 `edge_count`，不是查询结果：把边存两份的实现在**查询上完全正确**，
    只有这个数会翻倍。
    """
    assert g.edge_count == 4, f"边段里有 {g.edge_count} 条，应该是 4"


def test_the_edge_count_is_the_number_of_records_on_disk(tmp_path):
    """边数是**盘上的记录数**（文件大小 ÷ 17），不是内存集合的大小。

    "从内存里数出 4"的实现，即使盘上真的写了两份（8 条记录）也会报 4——
    所以这条判据必须同时看**文件大小**与**重新打开之后的读数**。
    """
    path = tmp_path / "graph.edges"
    s = GraphSegment(path, create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    s.add_edge(0, 1)                       # 同一条边写第二遍
    assert s.edge_count == 4, f"重复写一条边之后变成了 {s.edge_count} 条"
    assert path.stat().st_size == 4 * RECORD_BYTES, (
        f"边段 {path.stat().st_size} 字节，4 条记录应该是 {4 * RECORD_BYTES}")
    again = GraphSegment(path)             # 重新打开：读数只能来自文件
    assert again.edge_count == 4
    assert len(again.edge_records()) == 4
    assert [edge.pair for edge in again.edge_records()] == EDGES
    again.close()
    s.close()


def test_the_same_edge_twice_is_one_record_and_one_kind(tmp_path):
    """同一个端点对写第二遍是**幂等**的（真数据里 `follows` 的主键就是这一对）。

    但 `kind` 不同就当场报错：一条边只能有一个 kind，静默覆盖会让
    "这条边是什么关系"悄悄变成另一个意思。
    """
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    first = s.add_edge(7, 9, kind=1)
    again = s.add_edge(7, 9, kind=1)
    assert first == again == 0, f"同一条边拿到了两个边号：{first} / {again}"
    assert s.edge_count == 1 and s.out_neighbors(7) == [9]
    with pytest.raises(ValueError, match="kind"):
        s.add_edge(7, 9, kind=2)
    assert s.edge_count == 1, "报错的那次不许留下记录"
    s.close()


def test_the_edge_record_format_is_fixed_size():
    """记录格式（spec §5.3）：`src: i64, dst: i64, kind: u8` = **17 字节**。

    定长是"边号 = 记录号、偏移直接乘"的前提。加字段是格式变更，这条要**主动改红**。
    """
    assert RECORD.size == RECORD_BYTES == 17
    assert RECORD.pack(1, 2, 3) == struct.pack("<qqB", 1, 2, 3)


def test_a_nineteen_digit_id_round_trips(tmp_path):
    """真数据里的 id 是 19 位整数（实测 `2077887321098265864`），比 i32 大得多。

    记录写成 `<ii` 时，这条会在写盘时炸——而它只是"极端但真实"的一条数据。
    """
    path = tmp_path / "graph.edges"
    s = GraphSegment(path, create=True)
    assert s.add_edge(BIG_ID, BIG_ID - 1, kind=255) == 0
    assert s.edge_at(0).src == BIG_ID and s.edge_at(0).dst == BIG_ID - 1
    s.close()
    again = GraphSegment(path)
    assert again.edge_at(0).kind == 255
    assert again.out_neighbors(BIG_ID) == [BIG_ID - 1]
    again.close()


def test_an_id_outside_i64_is_refused_by_name(tmp_path):
    """超出 i64 当场报中文错（不是 `struct.error`）——报错的人读的就是那一句。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    with pytest.raises(ValueError, match="i64"):
        s.add_edge(2**63, 0)
    assert s.edge_count == 0, "报错之前不许写盘"
    s.close()


def test_a_truncated_tail_names_the_record_it_died_on(tmp_path):
    """少半个记录 ⇒ 报中文错**并指出第几条**，不是把尾巴当成"就到这儿了"。

    指出记录号很关键：装载是批量跑的，一句"文件坏了"没法定位到哪条边。
    定长记录有这个廉价判据（大小必须是 17 的整数倍）——行段没有，所以那边只能逐行验前缀。
    """
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    for i in range(5):
        s.add_edge(i, i + 1)
    s.close()
    p.write_bytes(p.read_bytes()[:-3])                 # 砍掉最后一条记录的尾巴
    with pytest.raises(ValueError, match="第 5 条记录") as caught:
        GraphSegment(p)
    assert "截断" in str(caught.value), f"没说是截断：{caught.value}"


def test_a_duplicated_endpoint_pair_in_the_file_is_refused(tmp_path):
    """盘上出现两条端点相同的记录 ⇒ 拒绝打开并指出是第几条。

    I-MODEL 说每条边恰好一条记录；两条记录会让邻接里出现两条同样的边，
    而查询**一条错都不报**。"边只存一份"这条判据的极端形式就是这个。
    """
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    with open(p, "ab") as handle:                      # 绕过对象，直接再写一条同样的边
        handle.write(RECORD.pack(0, 1, 0))
    with pytest.raises(ValueError, match="第 2 条记录") as caught:
        GraphSegment(p)
    assert "(0, 1)" in str(caught.value) and "一条边只能有一条记录" in str(caught.value), (
        f"没指出来是哪一对端点：{caught.value}")


def test_create_does_not_clear_an_existing_segment(tmp_path):
    """`create=True` 遇到非空的段文件**报错**——静默清空会把提交过的边删掉。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    with pytest.raises(ValueError, match="非空"):
        GraphSegment(p, create=True)
    assert p.stat().st_size == RECORD_BYTES, "报错之后原文件一个字节都不该动"


def test_a_missing_file_without_create_is_not_silently_created(tmp_path):
    """拼错路径时**不静默建一个空段**：空段读出来是 0 条边，像一个"还没有数据的正常段"。"""
    p = tmp_path / "nope.edges"
    with pytest.raises(FileNotFoundError, match="显式 create=True"):
        GraphSegment(p)
    assert not p.exists()


def test_a_path_that_is_not_named_edges_is_refused(tmp_path):
    """主文件必须叫 `<名字>.edges`——否则派生结构的路径会各拼一次、迟早分叉。"""
    with pytest.raises(ValueError, match=r"\.edges"):
        GraphSegment(tmp_path / "graph.dat", create=True)
    with pytest.raises(ValueError, match="不能是空的"):
        GraphSegment(tmp_path / ".edges", create=True)


# ================================================================ 判据 2：两个方向互为反向

def test_both_directions_work_and_are_reverses_of_each_other(g):
    assert sorted(g.out_neighbors(0)) == [1, 2]
    assert sorted(g.in_neighbors(2)) == [0, 1]
    assert sorted(g.out_neighbors(2)) == [0]
    assert sorted(g.in_neighbors(0)) == [2]


def test_the_two_directions_are_reverses_on_a_reversed_graph(g, tmp_path):
    """**独立的"互为反向"判据**：把同一个边集反着写一遍，两个方向必须互换。

    这条不依赖任何实现细节：`rev` 的出邻接就是对原图的入邻接。
    入邻接按 `src` 建的实现（写成跟出邻接对称的那一套）会在这里红。
    """
    rev = GraphSegment(tmp_path / "rev.edges", create=True)
    for a, b in EDGES:
        rev.add_edge(b, a, kind=0)
    rev.seal()
    for node in (0, 1, 2):
        assert sorted(rev.out_neighbors(node)) == sorted(g.in_neighbors(node)), (
            f"反图的出邻接与原图的入邻接不一致（节点 {node}）")
        assert sorted(rev.in_neighbors(node)) == sorted(g.out_neighbors(node)), (
            f"反图的入邻接与原图的出邻接不一致（节点 {node}）")
    rev.close()


def test_a_self_loop_is_in_both_directions(tmp_path):
    """自环 `0→0` 在两个方向里都要在——"两个方向共用一份"的实现会让其中一个空掉。"""
    s = GraphSegment(tmp_path / "loop.edges", create=True)
    s.add_edge(0, 0)
    s.add_edge(0, 1)
    s.seal()
    assert s.out_neighbors(0) == [0, 1], "出邻接里少了自环"
    assert s.in_neighbors(0) == [0], "入邻接里少了自环"
    assert s.in_neighbors(1) == [0]
    s.close()


def test_a_node_that_only_appears_as_a_target_has_no_out_neighbors(tmp_path):
    """只当过终点的节点（1 只被 0→1 指着）：出邻接是**空**，不是"没这个节点"。

    它与"节点根本不在图里"走的是两条不同的路（空切片 vs 二分查不到），
    两条都要有直接用例——只测其中一条的话，另一条写错也没人知道。
    **封存前（扫边段）与封存后（走 CSR）两条路都要断一遍**：它们有不同的实现。
    """
    s = GraphSegment(tmp_path / "star.edges", create=True)
    s.add_edge(0, 1)
    s.add_edge(0, 2)
    for stage in ("扫边段", "走 CSR"):
        assert s.out_neighbors(1) == [], f"{stage}：只被指着的节点不该有出边"
        assert s.in_neighbors(0) == [], f"{stage}：只指别人的节点不该有入边"
        assert sorted(s.out_neighbors(0)) == [1, 2], f"{stage}：出邻接不对"
        assert sorted(s.in_neighbors(1)) == [0], f"{stage}：入邻接不对"
        s.seal()
    s.close()


def test_a_node_with_no_edges_is_not_invented(g, raw):
    """没有边的节点返回空，**不是报错、也不是造出一个空邻接**。

    两种实现里的两条路都断：走 CSR 的（`g`）走二分查不到，扫边段的（`raw`）走过滤。
    """
    assert g.out_neighbors(999) == []
    assert g.in_neighbors(999) == []
    assert raw.out_neighbors(999) == []
    assert raw.in_neighbors(999) == []


# ================================================================ 判据 3：CSR 是派生的

def test_seal_writes_both_csr_files_and_the_queries_use_them(g):
    """封存真的建了两份派生结构，而且查询**真的读了它们**。

    "读了它们"这一半不能省：只断"文件在"的话，一个把 CSR 写完就再不碰、
    每次查询都扫边段的实现照样全绿——而"CSR 有没有调用方"正是这个 Task 要证明的事
    （spec §11 原则 2）。
    """
    assert g.has_csr, "封存之后两份派生结构都该在盘上"
    assert g.sealed
    assert g.out_path.stat().st_size > 0 and g.in_path.stat().st_size > 0
    snapshot = (g.csr_lookups, g.csr_fallbacks, g.edge_reads)
    assert sorted(g.in_neighbors(2)) == [0, 1]
    assert g.csr_lookups - snapshot[0] == 1, "这次查询没有走 CSR"
    assert g.csr_fallbacks == snapshot[1], "CSR 在，不该退回扫边段"
    assert g.edge_reads - snapshot[2] == 2, (
        "入邻接命中 2 条边，走 CSR 的查询只该读那 2 条记录（而不是全部 4 条）")


def test_sealing_reports_how_many_entries_it_wrote(tmp_path):
    """`seal()` / `rebuild_csr()` 返回写进去的条目数（出 + 入），封存两次是幂等的。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    assert s.seal() == 8, "4 条边 × 2 个方向 = 8 条条目"
    assert s.seal() == 8, "封存两次应该幂等"
    s.close()


def test_without_a_csr_the_answers_come_from_scanning_the_edge_segment(raw):
    """没封存（没有 CSR）时照样答得对，只是**取数动作变成"读全部"**。

    这条同时是"退回扫边段"这条路的存在性用例：CSR 是派生结构，
    它不在的时候数据也要读得出来。
    """
    snapshot = (raw.csr_lookups, raw.csr_fallbacks, raw.edge_reads)
    assert sorted(raw.out_neighbors(0)) == [1, 2]
    assert raw.csr_lookups == snapshot[0], "没有 CSR 却记了一次 CSR 查询"
    assert raw.csr_fallbacks - snapshot[1] == 1
    assert raw.edge_reads - snapshot[2] == 4, "退回扫边段要读全部 4 条记录"
    assert not raw.has_csr, "读路径绝不顺手把 CSR 建回来"


def test_the_csr_matches_the_edge_segment_row_by_row(g):
    """封存后 CSR 与边段逐条相符——这是 I-MODEL 在图那一侧的样子。

    **直接解盘上的 `.out`/`.in`**，再与边段逐条对：计划原文这条只查了 `edge_set`
    （内存里的端点对），"CSR 里到底存了什么"其实没被对拍。
    """
    records = g.edge_records()
    out = CSR.from_bytes(g.out_path.read_bytes(), where="graph.out")
    into = CSR.from_bytes(g.in_path.read_bytes(), where="graph.in")
    for node in range(3):
        want_out = sorted(edge.edge_id for edge in records if edge.src == node)
        want_in = sorted(edge.edge_id for edge in records if edge.dst == node)
        assert sorted(out.of(node)) == want_out, f"出邻接的条目与边段不符（节点 {node}）"
        assert sorted(into.of(node)) == want_in, f"入邻接的条目与边段不符（节点 {node}）"
        assert g.out_neighbors(node) == [records[i].dst for i in want_out]
        assert g.in_neighbors(node) == [records[i].src for i in want_in]
        for dst in g.out_neighbors(node):
            assert (node, dst) in g.edge_set
        for src in g.in_neighbors(node):
            assert (src, node) in g.edge_set
    assert len(out) == len(into) == 3, "两个方向声明的节点集合必须一样"
    assert out.n_entries == into.n_entries == len(records) == 4


def test_the_csr_is_derived_and_can_be_rebuilt(g):
    """删掉 CSR 文件，从边段重建，**逐条相同**。

    这条同时证明"边段是事实来源、CSR 是索引"——反过来写（CSR 里存边）
    会让重建结果与原来不同，或者干脆重建不出来。
    """
    before_out = {n: sorted(g.out_neighbors(n)) for n in range(3)}
    before_in = {n: sorted(g.in_neighbors(n)) for n in range(3)}
    g.drop_csr_for_test()
    g.rebuild_csr()
    assert {n: sorted(g.out_neighbors(n)) for n in range(3)} == before_out
    assert {n: sorted(g.in_neighbors(n)) for n in range(3)} == before_in


def test_dropping_the_csr_keeps_the_answers_and_costs_more_reads(g):
    """**派生结构的最强形式**：删了它，答案不变、取数动作变多、而且不许顺手建回来。

    只断"答案不变"的话，`drop_csr_for_test()` 可以是个空操作（或者只删文件、
    内存里的那份照用），`rebuild_csr()` 也可以是——判据会变成恒真。
    """
    before = {n: (sorted(g.out_neighbors(n)), sorted(g.in_neighbors(n))) for n in range(3)}
    g.drop_csr_for_test()
    assert not g.has_csr, "drop 之后盘上不该还有 CSR"
    snapshot = (g.csr_lookups, g.csr_fallbacks, g.edge_reads)
    after = {n: (sorted(g.out_neighbors(n)), sorted(g.in_neighbors(n))) for n in range(3)}
    assert after == before, "CSR 是派生的：删了它答案不能变"
    assert g.csr_lookups == snapshot[0], "CSR 不在，不该记一次 CSR 查询"
    assert g.csr_fallbacks - snapshot[1] == 6, "6 次查询每次都要退回扫边段"
    assert g.edge_reads - snapshot[2] == 6 * 4, "每次退回都要读全部 4 条边记录"
    assert not g.has_csr, "读路径绝不顺手把 CSR 建回来（那会让这条判据恒真）"


def test_the_rebuilt_csr_is_byte_identical_to_the_sealed_one(g):
    """重建出来的两份 CSR 与封存那份**逐字节相同**——而且等于从边段独立拼出来的那份。

    前一半是"重建可复现"，后一半才是"重建对了"：字节相同只证明两次走的是同一条路。
    """
    sealed = (g.out_path.read_bytes(), g.in_path.read_bytes())
    assert sealed[0] and sealed[1], "封存那份是空的——这条判据就成了比较两个空文件"
    g.drop_csr_for_test()
    assert g.rebuild_csr() == 8
    assert (g.out_path.read_bytes(), g.in_path.read_bytes()) == sealed
    records = g.edge_records()
    nodes = {0, 1, 2}
    expected_out = CSR(nodes, [(edge.src, edge.edge_id) for edge in records])
    expected_in = CSR(nodes, [(edge.dst, edge.edge_id) for edge in records])
    assert g.out_path.read_bytes() == expected_out.to_bytes()
    assert g.in_path.read_bytes() == expected_in.to_bytes()


def test_a_read_after_the_file_shrank_under_it_is_refused(raw, monkeypatch):
    """`fstat` 与真读之间文件被截断（竞态）⇒ 报"外部截断"，**不拿零字节补齐一条假边**。

    定长记录里"大小必须是 17 的整数倍"是**打开时**量的，而字节是**读的时候**拿的：
    两次看的是两个时刻。这条竞态没法靠改文件稳定复现（改了文件，边数也跟着变了），
    所以直接构造一次短读——把 `_read_at` 包一层。
    """
    real = raw._read_at

    def short(start, n_bytes):
        blob = real(start, n_bytes)
        return blob[:-5] if n_bytes == RECORD_BYTES else blob

    monkeypatch.setattr(raw, "_read_at", short)
    with pytest.raises(ValueError, match="外部截断"):
        raw.edge_at(0)
    assert raw.edge_reads == 1, "取数动作计数要在读到坏数据之前就记上（它是一次取数）"


def test_a_half_written_derived_structure_is_not_a_healthy_seal(tmp_path):
    """崩在两次 `os.replace` 之间（只落了一份 CSR）：**两份都算才叫齐**，但不许再加边。

    半份状态是"封存"这一步唯一的中间态。查询要照样对（有哪份用哪份、缺的那份退回
    扫边段）——派生结构从来不是事实来源；但"这一段封存过"的判据要宽（有就按封存算），
    否则追加会让盘上那份 CSR 悄悄过期。
    """
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    s.seal()
    s.close()
    half = GraphSegment(p)
    half.in_path.unlink()                      # 模拟只落了 .out（崩在第二次 replace 之前）
    half.close()
    again = GraphSegment(p)
    assert not again.has_csr, "只有一份派生结构不算齐全"
    assert again.sealed, "盘上有派生结构就按封存算"
    assert sorted(again.out_neighbors(0)) == [1, 2], "有的那份要照用"
    assert sorted(again.in_neighbors(2)) == [0, 1], "缺的那份退回扫边段"
    with pytest.raises(ValueError, match="封存"):
        again.add_edge(1, 0)
    again.close()


def test_the_csr_is_rebuilt_from_the_edge_segment_file_not_from_memory(g):
    """重建的事实来源是**边段文件**：绕过对象往文件尾加一条记录，重建必须看得见它。

    从内存里那张"端点对 → 边号"表拼一份的实现，重建出来会**少这一条边**——
    而"CSR 能从边段重建"这句话就不成立了（内存表是写路径的便利，不是事实来源）。
    """
    assert g.edge_count == 4
    with open(g.path, "ab") as handle:
        handle.write(RECORD.pack(1, 0, 7))             # 一条新边：1→0，kind=7
    assert g.edge_count == 5, "边数必须来自文件大小"
    assert g.rebuild_csr() == 10
    assert sorted(g.out_neighbors(1)) == [0, 2], "重建出来的出邻接少了刚加进去的那条边"
    assert sorted(g.in_neighbors(0)) == [1, 2]
    assert g.edge_at(4).kind == 7, "边号 4 就是文件里第 5 条记录"
    assert [edge.pair for edge in g.edge_records()][-1] == (1, 0), (
        "记录表也必须来自文件：从内存那张表答会少这一条")
    assert len(g.edge_set) == 5


def test_a_corrupt_csr_is_refused_by_name_and_rebuild_fixes_it(g):
    """坏掉的派生结构**当面报错**（不是当成"这个节点没有邻居"），而且能重建修好。

    "当成没有邻居"是最危险的静默错：空邻接与"真的没有邻居"长得一模一样。
    重建不需要先读那份坏文件，所以这条修得回来。
    """
    g.close()
    again = GraphSegment(g.path)
    again.out_path.write_bytes(b"not a csr at all")
    with pytest.raises(ValueError, match=r"graph\.out") as caught:
        again.out_neighbors(0)
    assert "魔数" in str(caught.value), f"没说是这份文件坏了：{caught.value}"
    assert again.rebuild_csr() == 8
    assert sorted(again.out_neighbors(0)) == [1, 2]
    again.close()
    third = GraphSegment(g.path)                        # 重建结果真的落盘了
    assert sorted(third.out_neighbors(0)) == [1, 2]
    assert sorted(third.in_neighbors(2)) == [0, 1]
    third.close()


def test_the_csr_survives_a_reopen_and_is_still_used(tmp_path):
    """封存之后重开：派生结构还在盘上，查询**还是走它**（不是退回扫边段）。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    for a, b in EDGES:
        s.add_edge(a, b)
    s.seal()
    s.close()
    again = GraphSegment(p)
    assert again.has_csr and again.sealed
    snapshot = (again.csr_lookups, again.csr_fallbacks, again.edge_reads)
    assert sorted(again.out_neighbors(0)) == [1, 2]
    assert again.csr_lookups - snapshot[0] == 1
    assert again.csr_fallbacks == snapshot[1] == 0
    assert again.edge_reads - snapshot[2] == 2
    again.close()


def test_an_empty_segment_seals_into_a_valid_empty_csr(tmp_path):
    """一条边都没有的段也能封存：两份 CSR 是**合法的空索引**（不是"文件不存在"）。

    "空"与"没有"必须分得开：把空 CSR 当成"缺少派生结构"的实现会退回扫边段
    （答案仍然对，但派生结构白建了），而"空文件 = 坏文件"的实现在这里直接报错。
    """
    s = GraphSegment(tmp_path / "empty.edges", create=True)
    assert s.seal() == 0
    assert s.has_csr
    assert s.edge_count == 0
    snapshot = (s.csr_lookups, s.csr_fallbacks)
    assert s.out_neighbors(0) == [] and s.in_neighbors(0) == []
    assert s.csr_lookups - snapshot[0] == 2, "空图也该走 CSR"
    assert s.csr_fallbacks == snapshot[1]
    s.close()


def test_adding_an_edge_after_sealing_is_refused(g):
    """封存之后不许再加边：盘上的 CSR 会与边段不再相符，而那种不一致**不报错**。"""
    with pytest.raises(ValueError, match="封存"):
        g.add_edge(1, 0)
    assert g.edge_count == 4


def test_a_reopened_sealed_segment_also_refuses_new_edges(tmp_path):
    """重开之后"这一段封存过"同样要认出来（判据：盘上有派生结构）。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.seal()
    s.close()
    again = GraphSegment(p)
    assert again.sealed
    with pytest.raises(ValueError, match="封存"):
        again.add_edge(1, 0)
    again.close()


def test_an_unsealed_segment_still_takes_edges_after_a_reopen(tmp_path):
    """没封存的段重开之后**照样能加边**（别把"封存过"认成"打开过"）。"""
    p = tmp_path / "grow.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    again = GraphSegment(p)
    assert not again.sealed and not again.has_csr
    assert again.add_edge(1, 2) == 1
    assert again.out_neighbors(1) == [2]
    again.close()


# ================================================================ 类型校验与生命周期

@pytest.mark.parametrize("bad", [None, True, False, 1.0, "0", (0,)])
def test_a_node_that_is_not_an_int_is_refused(tmp_path, bad):
    """节点号必须是整数：`None` 先判、`bool` 单独挡、字符串/浮点一律拒。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    with pytest.raises(ValueError, match="必须是整数|不能是 None"):
        s.add_edge(bad, 1)
    with pytest.raises(ValueError, match="必须是整数|不能是 None"):
        s.add_edge(0, bad)
    with pytest.raises(ValueError, match="必须是整数|不能是 None"):
        s.out_neighbors(bad)
    assert s.edge_count == 0
    s.close()


@pytest.mark.parametrize("bad", [-1, 256, 1000])
def test_a_kind_outside_the_u8_range_is_refused(tmp_path, bad):
    """`kind` 是 u8（0…255）：越界当场报，不静默截成低 8 位。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    with pytest.raises(ValueError, match="kind"):
        s.add_edge(0, 1, kind=bad)
    assert s.edge_count == 0
    s.close()


def test_the_edge_kind_survives_a_round_trip_and_a_reopen(tmp_path):
    """`kind` 真的存进了记录里：换个 kind 重开之后还读得回来。"""
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1, kind=3)
    s.add_edge(0, 2, kind=0)
    assert [edge.kind for edge in s.edge_records()] == [3, 0]
    s.seal()
    s.close()
    again = GraphSegment(p)
    assert [edge.kind for edge in again.edge_records()] == [3, 0]
    assert again.edge_at(0).kind == 3
    again.close()


def test_an_edge_id_out_of_range_is_refused(tmp_path):
    """边号越界**当场报**（不回绕到别的一条边上去）。"""
    s = GraphSegment(tmp_path / "graph.edges", create=True)
    s.add_edge(0, 1)
    with pytest.raises(IndexError, match="边号越界"):
        s.edge_at(1)
    with pytest.raises(IndexError, match="边号越界"):
        s.edge_at(-1)
    with pytest.raises(ValueError, match="必须是整数"):
        s.edge_at(True)
    s.close()


def test_the_files_layout_matches_the_segment_kind_registry(tmp_path):
    """三份文件的路径只用 `segment_kind` 拼一次：`<名字>.edges` / `.out` / `.in`。"""
    s = GraphSegment(tmp_path / "seg-0001.edges", create=True)
    assert s.path.name == "seg-0001.edges"
    assert s.out_path.name == "seg-0001.out"
    assert s.in_path.name == "seg-0001.in"
    assert s.out_path.parent == s.in_path.parent == s.path.parent
    s.close()


def test_close_is_idempotent_and_use_after_close_is_refused(tmp_path):
    p = tmp_path / "graph.edges"
    s = GraphSegment(p, create=True)
    s.add_edge(0, 1)
    s.close()
    s.close()                                          # 幂等
    with pytest.raises(ValueError, match="已关闭"):
        s.add_edge(1, 2)
    with pytest.raises(ValueError, match="已关闭"):
        s.edge_count
    again = GraphSegment(p)
    assert again.edge_count == 1
    again.close()


def test_the_context_manager_closes_the_segment(tmp_path):
    """`with` 出来的段在退出时已经落盘并关闭（与行段同一个协议）。"""
    with GraphSegment(tmp_path / "graph.edges", create=True) as s:
        s.add_edge(0, 1)
    with pytest.raises(ValueError, match="已关闭"):
        s.add_edge(1, 2)
    again = GraphSegment(tmp_path / "graph.edges")
    assert again.edge_count == 1, "退出 with 时没落盘"
    again.close()


# ================================================================ CSR 本体的直接用例
# `CSR` 是被 `GraphSegment` 调用的，但下面这些路（坏文件、越界节点、拷贝语义）
# 走不到图段那一层，只能直接测——"没被调用的代码要有直接用例"。

def test_csr_looks_up_only_the_entries_of_that_node():
    """条目按 (节点, 边号) 排好；查一个节点只拿它自己的条目。"""
    csr = CSR([0, 1, 2], [(1, 7), (0, 9), (1, 3), (2, 5)])   # 入参乱序
    assert csr.of(0) == [9]
    assert csr.of(1) == [3, 7], "同一个节点的条目要按边号升序"
    assert csr.of(2) == [5]
    assert csr.of(3) == [] and csr.of(-1) == []
    assert len(csr) == 3 and csr.n_entries == 4
    assert csr.node_ids == [0, 1, 2] and csr.offsets == [0, 1, 3, 4]


def test_csr_refuses_an_entry_whose_node_is_not_declared():
    """条目引用了没声明的节点 ⇒ **当场报错**。

    计划样例把这种条目留在数组里、而 offsets 又数不到它，于是那条边**静默**
    从邻接里消失（边段里还在，谁都查不到）。
    """
    with pytest.raises(ValueError, match="没声明"):
        CSR([0], [(1, 5)])
    with pytest.raises(ValueError, match="没声明"):
        CSR([], [(0, 0)])


def test_csr_refuses_the_same_edge_twice_under_one_node():
    """同一条边在一个节点下出现两次 ⇒ 报错（邻接里它会被数成两条边）。"""
    with pytest.raises(ValueError, match="出现了两次"):
        CSR([0], [(0, 1), (0, 1)])


def test_csr_refuses_a_malformed_entry():
    """条目必须是恰好两个元素的元组：字符串会被逐字符拆开，那不叫一条条目。"""
    with pytest.raises(ValueError, match="两个元素"):
        CSR([0], [(0, 1, 2)])
    with pytest.raises(ValueError, match="逐字符"):
        CSR([0], ["ab"])
    with pytest.raises(ValueError, match="必须是整数"):
        CSR([0], [("ab", 1)])


def test_the_returned_entries_are_a_copy():
    """`of()` 返回副本：调用方改它不能改到索引本身。"""
    csr = CSR([0], [(0, 1), (0, 2)])
    got = csr.of(0)
    got.clear()
    got.append(99)
    assert csr.of(0) == [1, 2]


def test_csr_round_trips_through_bytes():
    """编解码往返：逐节点条目相同，且**同一份边集编出同一串字节**。"""
    csr = CSR([0, 1, 2], [(1, 7), (0, 9), (1, 3), (2, 5)])
    again = CSR.from_bytes(csr.to_bytes())
    assert again.node_ids == csr.node_ids
    assert again.offsets == csr.offsets
    for node in (0, 1, 2, 3):
        assert again.of(node) == csr.of(node)
    shuffled = CSR([2, 0, 1], [(2, 5), (1, 3), (0, 9), (1, 7)])
    assert shuffled.to_bytes() == csr.to_bytes(), "入参顺序不同的同一份边集要编出同样的字节"


def test_csr_refuses_a_truncated_or_foreign_file():
    """截断的、魔数不对的字节都**当场报错**。

    "解不出来就当空索引"是最坏的兜底：空索引与"这个节点没有邻居"长得一样。
    """
    csr = CSR([0, 1], [(0, 1), (1, 2)])
    blob = csr.to_bytes()
    with pytest.raises(ValueError, match="截断"):
        CSR.from_bytes(blob[:-1])
    with pytest.raises(ValueError, match="魔数"):
        CSR.from_bytes(b"XXXX" + blob[4:])
    with pytest.raises(ValueError, match="不完整"):
        CSR.from_bytes(blob[:6])
    with pytest.raises(ValueError, match="字节"):
        CSR.from_bytes("不是字节")


def _csr_blob(nodes, entries, offsets) -> bytes:
    """按 `csr.py` 的文件格式手工拼一份字节——伪造坏文件用（**不经过 `CSR`**）。"""
    return (struct.pack("<4sII", b"CSR1", len(nodes), len(entries))
            + b"".join(struct.pack("<q", n) for n in nodes)
            + b"".join(struct.pack("<q", e) for e in entries)
            + b"".join(struct.pack("<q", o) for o in offsets))


@pytest.mark.parametrize("nodes, entries, offsets, message", [
    ([0, 1, 2], [1, 2], [0, 2, 1, 2], "不单调"),     # 偏移倒退：二分查找会取到错的一段
    ([0], [1], [0, 0], "末项"),                     # 偏移没数到全部条目
    ([0, 1], [1], [0, 1, 2], "末项"),               # 偏移数多了（条目只有 1 条）
    ([1, 1], [1, 2], [0, 1, 2], "严格升序"),         # 节点号重复：二分查找取错段
    ([0], [3, 1], [0, 2], "升序"),                  # 同一节点下边号乱序：重建不可复现
])
def test_csr_refuses_a_file_whose_offsets_do_not_add_up(nodes, entries, offsets, message):
    """一份结构不自洽的 CSR 文件 ⇒ 拒绝（不返回一个"能用一半"的索引）。

    五种坏法各有一条：偏移倒退、偏移少算、偏移多算、节点号不升序、同一节点下边号乱序。
    报的都是"这份派生结构坏了"，而不是**静默**给出一个少几条边的邻接。
    """
    with pytest.raises(ValueError, match=message) as caught:
        CSR.from_bytes(_csr_blob(nodes, entries, offsets))
    assert "CSR" in str(caught.value), f"报错里没说是 CSR：{caught.value}"


def test_csr_refuses_a_negative_edge_id():
    """负的边号不是"边号"：边号从 0 起，负数是算错了——当场报，别让它去索引数组尾部。"""
    with pytest.raises(ValueError, match="负数"):
        CSR([0], [(0, -1)])
    with pytest.raises(ValueError, match="负数"):
        CSR.from_bytes(_csr_blob([0], [-1], [0, 1]))


def test_a_good_hand_built_blob_loads():
    """上面那份手工拼的字节在**结构自洽**时要能正常解出来。

    没有这一条，`_csr_blob` 写错了（比如字段顺序拼反）会让上面五条"拒绝"的用例
    全部因为另一个原因红——那种红看起来一样，却不是这条判据在起作用。
    """
    csr = CSR.from_bytes(_csr_blob([0, 1], [7, 8], [0, 1, 2]))
    assert csr.of(0) == [7] and csr.of(1) == [8]
    assert csr.to_bytes() == _csr_blob([0, 1], [7, 8], [0, 1, 2])

```

Run: `python -m pytest -q tests/test_graph_segment.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'sentidb.storage.graph_segment'`（**实施后**：`60 passed`）

- [ ] **Step 2: 实现（CSR 存边号 + 图段）**

```python
# src/sentidb/storage/csr.py
"""CSR（压缩稀疏行）邻接：**条目是边号**，出/入各一份。

## 为什么是 CSR 而不是指针链

追加式存储下指针链要**就地改**（插入一条边要改两个节点的指针），而就地改与
"追加 + 墓碑"这个模式冲突。CSR 是**批构建**的——它正好落在"封存时构建派生结构"
这个既有模式上（向量段的 `.ids` 就是这么建的，spec §5.3 也把两者并排写）。

## 形状（逐字对着 spec §5.3）

    node_ids: 升序去重的节点号（i64）
    entries:  按 (节点, 边号) 升序排好的**边号**数组（i64）
    offsets:  长度 = 节点数 + 1；节点 k 的条目是 entries[offsets[k]:offsets[k+1]]

**条目存边号，不存邻居 id**——这是与计划 Task 6 Step 2 样例的实质差别（见计划的 G109）：
spec §5.3 把 CSR 写成"按 src/dst 排序的**边号** + 偏移数组"，而计划样例存的是邻居 id。
边号严格更强：邻居 id 丢掉了 `kind`（同一条边是"关注"还是"拉黑"就分不出来了），
而两个只有 `kind` 不同的平行边在邻居值里长得一模一样（`sorted(set(...))` 那种写法
会把其中一条**静默**吃掉）。存边号还让"这一条目指向哪条边"可以被逐条对拍
（`test_the_csr_matches_the_edge_segment_row_by_row`）。

**offsets 必须单调不减**——不单调的话二分查找会返回错误区间，而那种错表现为
"某些节点的邻居少了几条"，一条错都不报。构造与解码**两处**都验它。

## 一份解不出来的东西（如实写下）

文件里存的是"条目 + 偏移"，**不是"条目 + 每个条目属于谁"**——每条条目属于哪个节点是
由 offsets 反推的。所以一份被**伪造**的 offsets（切片仍然升序、总长度也对）可以把
条目划到错的节点名下，本模块察觉不了。本模块能验的是结构：节点号严格升序、
offsets 首尾与条目数自洽、切片内部边号升序。要挡住伪造必须给文件加校验和，
那会改格式（`segment_kind` 钉的就是 `.out` / `.in` 这两个后缀）。这条留给
"派生结构要不要校验和"的后续裁定。
"""
from __future__ import annotations

import bisect
import struct

#: 文件魔数。**必须有**：一份被别的什么东西覆盖过的文件不能读成"一个空 CSR"
#: （空 CSR 是合法状态，两者必须分得开——它与行段"没有文件头"的裁定相反，
#: 因为行段的载荷自带 JSON 语法，而这里全是定长整数，没有任何自证结构）。
MAGIC = b"CSR1"

#: 头：魔法 + 节点数 + 条目数。后面依次是节点号数组、条目数组、偏移数组，全部 i64。
_HEADER = struct.Struct("<4sII")
_I64 = struct.Struct("<q")


def checked_int(value, *, where: str) -> int:
    """节点号 / 边号 / `kind` 的类型校验。**构造、查询、解码三条路共用这一处。**

    顺序是刻意的（仓库规矩第 2 条）：**`None` 先于类型校验**——`None` 落进
    `isinstance` 分支会得到一句"必须是整数"，而真正该说的是"没有这个值"。
    `bool` 单独挡：`isinstance(True, int)` 为真，静默当 1 会让 `of(True)` 悄悄查了
    节点 1（与 `identity` / `row_segment` / `BTreeFile` 同一条裁定）。
    """
    if value is None:
        raise ValueError(f"{where}不能是 None（None 不是 0，也不是一个合法取值）")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}必须是整数，收到 {type(value).__name__}：{value!r}")
    return value


def checked_i64(value: int, *, where: str) -> int:
    """边段/CSR 里的整数都是 i64。超出范围**当场报错**（不是抛 `struct.error`）。"""
    if not -(2**63) <= value < 2**63:
        raise ValueError(f"{where} = {value} 超出 i64 的范围（-2^63 … 2^63-1）")
    return value


def _pair_of(item, *, where: str) -> tuple:
    """`(节点, 边号)` 必须是恰好两个元素的 `tuple`/`list`。

    字符串是序列：`tuple("ab")` 会**静默**给出 `('a', 'b')`（凭空造出一条条目），
    这与 G104 裁定三里"复合键只接受恰好两个元素的序列"是同一条裁定。
    """
    if isinstance(item, (tuple, list)):
        if len(item) == 2:
            return item[0], item[1]
        raise ValueError(f"{where}必须是 (节点, 边号) 两个元素，收到 {len(item)} 个：{item!r}")
    raise ValueError(
        f"{where}必须是 (节点, 边号) 元组，收到 {type(item).__name__}：{item!r}"
        f"（字符串会被逐字符拆开，那不叫一条条目）")


class CSR:
    """一个方向的邻接索引。**条目是边号**（见模块 docstring 的形状一节）。"""

    def __init__(self, node_ids, entries) -> None:
        """从 `(节点, 边号)` 列表构建。`node_ids` 是**允许出现**的全部节点。

        传进来的 `entries` 会被排序，**不改动入参**。条目引用的节点不在 `node_ids` 里
        ⇒ **当场报错**：计划样例把这种条目留在 `neighbors` 数组里、而 offsets 又数不到它，
        于是它**静默**从邻接里消失（那些边还在边段里，只是谁都查不到）。
        """
        seen_nodes = set()
        for node in node_ids:
            seen_nodes.add(checked_i64(checked_int(node, where="CSR 的节点号"),
                                       where="CSR 的节点号"))
        self.node_ids = sorted(seen_nodes)

        declared = set(self.node_ids)
        pairs: list[tuple[int, int]] = []
        seen_entries: set[tuple[int, int]] = set()
        for item in entries:
            node, edge_id = _pair_of(item, where="CSR 的条目")
            node = checked_i64(checked_int(node, where="CSR 条目的节点号"), where="CSR 条目的节点号")
            edge_id = checked_i64(checked_int(edge_id, where="CSR 条目的边号"), where="CSR 条目的边号")
            if node not in declared:
                raise ValueError(
                    f"CSR 的条目引用了没声明的节点 {node}（声明的节点是 "
                    f"{self.node_ids[:8]}{'…' if len(self.node_ids) > 8 else ''}）——"
                    f"留着它的话，offsets 数不到这一条，它会从邻接里静默消失")
            if edge_id < 0:
                raise ValueError(f"CSR 的边号不能是负数：{edge_id}")
            if (node, edge_id) in seen_entries:
                raise ValueError(
                    f"同一条边（边号 {edge_id}）在节点 {node} 下出现了两次——"
                    f"邻接里它会被数成两条边，而边段里只有一条")
            seen_entries.add((node, edge_id))
            pairs.append((node, edge_id))
        pairs.sort()                              # 按 (节点, 边号) 升序
        self.entries = [edge_id for _node, edge_id in pairs]
        self.offsets = self._offsets_of(pairs)
        self._check_shape(self.node_ids, self.entries, self.offsets)

    # ------------------------------------------------------------ 构造

    def _offsets_of(self, pairs: list[tuple[int, int]]) -> list[int]:
        """按节点升序走一遍排好序的条目，逐节点记下边界。

        **按 `node_ids` 数**才是对的：节点顺序与条目顺序是两件事，
        计划样例那种"邻居数组装全部条目、offsets 只数声明过的节点"会让两者错位。
        """
        offsets = [0]
        i = 0
        for node in self.node_ids:
            while i < len(pairs) and pairs[i][0] == node:
                i += 1
            offsets.append(i)
        assert offsets[-1] == len(pairs), (
            f"offsets 数到 {offsets[-1]}，条目有 {len(pairs)} 条——有条目没归到任何节点")
        return offsets

    @staticmethod
    def _check_shape(node_ids: list[int], entries: list[int], offsets: list[int]) -> None:
        """结构自洽。**构造与解码两处都过它**（解码那份可能来自盘上的坏文件）。

        参数三个都显式传：构造路径上 `self.offsets` 还没赋上，
        从 `self` 读会让这段校验在构造时自己炸——那比它要防的错更难查。
        """
        if len(offsets) != len(node_ids) + 1:
            raise ValueError(
                f"CSR 的 offsets 长度是 {len(offsets)}，应该是节点数 + 1 = "
                f"{len(node_ids) + 1}")
        if offsets[0] != 0:
            raise ValueError(f"CSR 的 offsets[0] 是 {offsets[0]}，必须是 0")
        if offsets[-1] != len(entries):
            raise ValueError(
                f"CSR 的 offsets 末项是 {offsets[-1]}，条目数是 {len(entries)}——"
                f"两者不符时二分查找会返回错误区间")
        for a, b in zip(offsets, offsets[1:]):
            if a > b:
                raise ValueError(
                    f"CSR 的 offsets 不单调（{a} 后面是 {b}）——"
                    f"不单调的话二分查找会返回错误区间，表现为『某些节点的邻居少了几条』，"
                    f"而一条错都不报")
        for a, b in zip(node_ids, node_ids[1:]):
            if a >= b:
                raise ValueError(
                    f"CSR 的节点号不是严格升序的（{a} 后面是 {b}）——"
                    f"二分查找会取到错的一段")
        for k, node in enumerate(node_ids):
            block = entries[offsets[k]: offsets[k + 1]]
            for a, b in zip(block, block[1:]):
                if a >= b:
                    raise ValueError(
                        f"CSR 节点 {node} 的边号不是升序的（{a} 后面是 {b}）——"
                        f"同一份边集重建出来的字节会不稳定")

    # ------------------------------------------------------------ 查

    def of(self, node: int) -> list[int]:
        """节点 `node` 的条目（**边号的副本**）。没声明的节点 ⇒ `[]`。

        返回的是**副本**：调用方 `pop()`/`sort()` 一下不能改到索引本身。
        """
        value = checked_i64(checked_int(node, where="CSR 查询的节点号"), where="CSR 查询的节点号")
        k = bisect.bisect_left(self.node_ids, value)
        if k >= len(self.node_ids) or self.node_ids[k] != value:
            return []
        return self.entries[self.offsets[k]: self.offsets[k + 1]]

    @property
    def n_entries(self) -> int:
        """条目总数（= 这个方向上的边数，**重复的平行边各算一条**）。"""
        return len(self.entries)

    def __len__(self) -> int:
        """节点数（含"声明了但一条边都没有"的节点）。"""
        return len(self.node_ids)

    # ------------------------------------------------------------ 编解码

    def to_bytes(self) -> bytes:
        """落盘用的字节。**同一边集 → 同一串字节**（重建与封存必须逐字节相同）。"""
        out = bytearray(_HEADER.pack(MAGIC, len(self.node_ids), len(self.entries)))
        out += b"".join(_I64.pack(node) for node in self.node_ids)
        out += b"".join(_I64.pack(edge_id) for edge_id in self.entries)
        out += b"".join(_I64.pack(offset) for offset in self.offsets)
        return bytes(out)

    @classmethod
    def from_bytes(cls, data: bytes, *, where: str = "CSR") -> "CSR":
        """从字节解出来。**任何结构上的不自洽都当场报错**（不返回一个"能用一半"的索引）。

        报错而不是"当成空索引"：空索引与"坏索引"看起来一样（都查不到东西），
        而前者会让"这一列/这个节点没有邻居"这句话变成假的。
        """
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ValueError(f"{where} 的内容必须是字节，收到 {type(data).__name__}")
        blob = bytes(data)
        if len(blob) < _HEADER.size:
            raise ValueError(f"{where} 连头都不完整：只有 {len(blob)} 字节")
        magic, n_nodes, n_entries = _HEADER.unpack(blob[:_HEADER.size])
        if magic != MAGIC:
            raise ValueError(
                f"{where} 的魔数不对（读到 {magic!r}）——这不是一份 CSR，"
                f"或者它被别的东西覆盖过")
        expected = _HEADER.size + (n_nodes + n_entries + n_nodes + 1) * _I64.size
        if len(blob) != expected:
            raise ValueError(
                f"{where} 的长度是 {len(blob)} 字节，按头里的 {n_nodes} 个节点、"
                f"{n_entries} 条条目算应该是 {expected}——文件被截断或者头不对")
        at = _HEADER.size
        node_ids = [_I64.unpack_from(blob, at + i * _I64.size)[0] for i in range(n_nodes)]
        at += n_nodes * _I64.size
        entries = [_I64.unpack_from(blob, at + i * _I64.size)[0] for i in range(n_entries)]
        at += n_entries * _I64.size
        offsets = [_I64.unpack_from(blob, at + i * _I64.size)[0] for i in range(n_nodes + 1)]

        obj = cls.__new__(cls)
        obj.node_ids = node_ids
        obj.entries = entries
        obj.offsets = offsets
        for edge_id in entries:
            if edge_id < 0:
                raise ValueError(f"{where} 里有负数边号 {edge_id}（边号从 0 起）")
        try:
            cls._check_shape(node_ids, entries, offsets)
        except ValueError as exc:
            raise ValueError(f"{where} 的结构不自洽：{exc}") from None
        return obj

```

```python
# src/sentidb/storage/graph_segment.py
"""图段：定长边记录 + **封存时构建的双向 CSR**。

## 边是一等实体，只存一份（spec §4.4）

    边段     X.edges    定长记录 `(src: i64, dst: i64, kind: u8)` = 17 字节，**没有文件头**
    出邻接   X.out      CSR：按 src 排序的**边号** + 偏移数组（封存时构建）
    入邻接   X.in       CSR：按 dst 排序的**边号** + 偏移数组（封存时构建）

**三条判据，每条都对着一个具体的错法**（计划 Task 6 的开头就是这么写的）：

1. **一条边只出现一次** —— 错法是把边存两份（出边一份、入边一份），于是**边数翻倍，
   而查询结果全对**。所以这条判据断的是 `edge_count`，而它**从文件大小算**
   （`st_size // 17`）：从内存集合数的实现在盘上真写了两份时**照样对**。
2. **两个方向都能查，且互为反向** —— 错法是 `in_neighbors` 直接返回 `out_neighbors`，
   或者入邻接按 src（而不是 dst）建。两份 CSR 的**唯一差别**是"按哪一端做键"。
3. **CSR 是派生的** —— 删掉 `.out`/`.in` 能从边段重建且逐条相同。这条必须**同时**
   断两件事：答案不变（退回扫边段），以及**取数动作变多**——只断答案的话，
   一个"从来不建也不读 CSR、每次都扫边段"的实现每一句都过（见计划的 G109）。
   计数器 `csr_lookups` / `csr_fallbacks` / `edge_reads` 就是为这条判据存在的。

## 与计划 Task 6 Step 2 样例的四处实质差别（见计划的 G109）

| 计划样例写的 | 为什么不行 | 这里的做法 |
|---|---|---|
| CSR 存**邻居 id** | spec §5.3 写的是"按 src/dst 排序的**边号** + 偏移数组"。邻居 id 丢掉 `kind`，两条只有 `kind` 不同的平行边在邻居值里一模一样（`sorted(set(...))` 会**静默**吃掉一条），而计划给这条变异配的用例**杀不掉它**（那个夹具里没有重复邻居，`set()` 前后完全一样） | CSR 存**边号**，于是"这一条目指向哪条边、什么 kind"可以逐条对拍 |
| 条目引用的节点不在 `node_ids` 里时，留在数组里、offsets 数不到 | 那条边**静默**从邻接里消失（边段里还在，谁都查不到） | 构造 CSR 时**当场报错** |
| 没有"读了多少条边记录"的读数 | 判据 3 变成恒真：一个从不碰 CSR 的实现照样全绿 | `edge_reads` / `csr_lookups` / `csr_fallbacks` 三个计数器 |
| 只有"删了再重建、答案相同"这一条 | 同上：`drop_csr_for_test()` 可以是个空操作、`rebuild_csr()` 也可以是 | 删掉之后**盘上不许再多出文件**、退回扫边段的读数要**恰好等于边数**、重建出来的字节要与封存那份**逐字节相同** |

## 两条本模块**不做**的事（如实写下，都留给后面的 Task）

1. **段级墓碑没接**（`X.del`）：边删不掉。与行段同一条边界（G106 推论 2）——
   接上来的时候要有一条"删掉的边不再出现在邻接里"的用例主动改红。
2. **节点号是整数，不是 `EntityKey`**：真数据里边的两个端点是 `CHAR(32)` 的
   `user_id`（实测 `follows` 4115 条、主键 `(follower_id, followee_id)`、0 条重复、
   0 条自环），而 spec §5.3 的边记录是 i64。**"`EntityKey` → 节点号"的那张表
   目前没有归属**（谱系上它属于统一提交那一层）。本模块只管"整数端点"这一段，
   不自己发明一套哈希（哈希撞了就是两条边合成一条，而那种错查不出来）。
3. **绕过对象往文件里写之后，写路径的幂等表不会自己刷新**：`add_edge` 的"这条边在不在"
   来自打开时扫出来的那张表（写路径要 O(1)，4,115 条边逐个全表扫是 O(n²)）。外部改
   文件是越界操作——**读路径全部以文件为准**（`edge_count` / `edge_records` / 邻接 /
   重建），所以读到的都是事实；但接着 `add_edge` 有可能再写一条重复记录，
   而那条重复会被**下一次打开**当场拒掉（`_scan` 的重复端点对检查）。
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

from sentidb.storage.csr import CSR, checked_i64, checked_int
from sentidb.storage.segment_kind import SegmentKind, derived_suffixes, suffix_of
from sentidb.storage.segments import TEMP_SUFFIX

#: 边记录的格式（spec §5.3：`src: i64, dst: i64, kind: u8`）。
#: **定长**是关键：边号 = 记录号，第 N 条的偏移就是 `N × 17`，不需要偏移表。
#: 加字段时这条常量与"边段大小必须是它的整数倍"要一起改——那是格式变更，
#: 不是"顺手多存一个字段"。
RECORD = struct.Struct("<qqB")
RECORD_BYTES = RECORD.size              # 17

#: `kind` 的取值上限（记录里它是一个 u8）。
KIND_MAX = 255

#: 图段主文件的后缀（`.edges`）。派生结构 `.out` / `.in` 就贴在同一个名字上——
#: 名字只从 `segment_kind` 取，读写两侧才不会各拼一次、迟早分叉。
MAIN_SUFFIX = suffix_of(SegmentKind.GRAPH)
OUT_SUFFIX, IN_SUFFIX = derived_suffixes(SegmentKind.GRAPH)

#: 每次读盘最多几条记录（只是别把整个大文件一次读进内存，与判据无关）。
_CHUNK_RECORDS = max(1, (1 << 20) // RECORD_BYTES)


@dataclass(frozen=True)
class Edge:
    """一条边记录。`edge_id` 就是它在边段里的记录号。"""

    edge_id: int
    src: int
    dst: int
    kind: int

    @property
    def pair(self) -> tuple[int, int]:
        """端点对 `(src, dst)`——边段里**唯一**，也是这条边的身份。"""
        return (self.src, self.dst)


class GraphSegment:
    """追加式定长边段 + 两套 CSR。

    `edge_count` 数的是**边段里的记录数**——它必须等于去重后的边数。
    存两份的实现（出边一份、入边一份）会让它翻倍，而**查询结果全对**：
    这就是为什么这条判据断的是这个数，而不是"查询对不对"。
    """

    def __init__(self, path, *, create: bool = False) -> None:
        self.path = Path(path)
        self.out_path, self.in_path = self.csr_paths_of(self.path)
        self._closed = False
        #: **单条**边记录的读取次数（一次 `edge_at` 加一）。**给判据用的，不是优化**：
        #: 一次"走了 CSR"的查询只读它命中的那几条，一次"退回扫边段"的查询读全部。
        self.edge_reads = 0
        #: 查询走了 CSR 的次数 / 退回扫边段的次数。一条"从不读 CSR"的实现在这两项上现形。
        self.csr_lookups = 0
        self.csr_fallbacks = 0
        #: 端点对 → (边号, kind)。**只服务写路径的幂等**（真数据的主键就是这对端点），
        #: 读路径一律走 CSR 或边段：查询若从这里答，CSR 就又一次变成没人用的摆设。
        self._identity: dict[tuple[int, int], tuple[int, int]] = {}
        self._out: CSR | None = None
        self._in: CSR | None = None
        # 盘上有派生结构 ⇒ 这一段封存过（崩在两次 os.replace 之间时只有一份，
        # 也按封存算：宁可不许追加，也不要让盘上的 CSR 悄悄过期）。
        self._sealed = self.out_path.is_file() or self.in_path.is_file()

        if create:
            if self.path.is_file() and self.path.stat().st_size > 0:
                raise ValueError(
                    f"create=True 却给了一个非空的边段：{self.path}"
                    f"（{self.path.stat().st_size} 字节）。create 是『从空开始』，"
                    f"静默清空会把已经提交过的边删掉——要重建请先自己删掉文件")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # buffering=0（raw I/O）：Python 自己的读缓冲是看不见的一层缓存，
            # 外部截断之后它还会拿旧字节服务后续读（行段/向量段都踩过这条路）。
            self._fh = open(self.path, "w+b", buffering=0)
        elif self.path.is_file():
            self._fh = open(self.path, "r+b", buffering=0)
        else:
            # **不给 create 就是不给建**：拼错路径时静默建一个空段，
            # 比报错危险得多（空段读出来是 0 条边，看起来像一个"还没有数据的正常段"）。
            raise FileNotFoundError(
                f"边段文件不存在：{self.path}（要新建请显式 create=True）")

        try:
            self._scan()
        except BaseException:
            self._fh.close()                # 打开失败不许留下一个半开的句柄
            self._closed = True
            raise

    # ------------------------------------------------------------ 路径

    @staticmethod
    def csr_paths_of(path) -> tuple[Path, Path]:
        """ `(出邻接, 入邻接)` 两份派生结构的路径：`<名字>.out` / `<名字>.in`。

        主文件必须叫 `<名字>.edges`——不检查的话，同一个边段在两处会派生出**不同**的
        CSR 路径（`with_suffix` 会拿最后一个点当后缀），而"另一处建的 CSR 我没看见"
        表现成"邻接少了几条边"，不报错。
        """
        name = Path(path).name
        if not name.endswith(MAIN_SUFFIX):
            raise ValueError(
                f"图段的主文件必须叫 <名字>{MAIN_SUFFIX}，收到 {name!r}——"
                f"它的派生结构 {OUT_SUFFIX}/{IN_SUFFIX} 要贴在同一个名字上")
        stem = name[: -len(MAIN_SUFFIX)]
        if not stem:
            raise ValueError(f"图段的名字不能是空的（{name!r} 只剩一个后缀）")
        return (Path(path).with_name(stem + OUT_SUFFIX),
                Path(path).with_name(stem + IN_SUFFIX))

    # ------------------------------------------------------------ 扫描

    def _scan(self) -> None:
        """打开时把边段读一遍，建"端点对 → (边号, kind)"表；**顺便校验格式**。

        定长记录有一个廉价的完整性判据（与向量段"文件大小必须是 `dim×4` 的整数倍"
        同一条）：大小必须是 17 的整数倍，否则最后那条记录被截断了。
        行段没有等价的一行话，所以那边只能逐行验长度前缀。

        重复的端点对**当场报错**：I-MODEL 说每条边恰好一条记录，而两条记录会让邻接里
        出现两条同样的边（查询结果看起来"多了一条边"，但不报错）。真数据里
        `follows` 的主键就是 `(follower_id, followee_id)`——重复边不该存在。
        """
        self._identity.clear()
        size = os.fstat(self._fh.fileno()).st_size
        if size % RECORD_BYTES:
            raise ValueError(
                f"边段的大小 {size} 字节不是记录长度 {RECORD_BYTES} 的整数倍——"
                f"第 {size // RECORD_BYTES + 1} 条记录被截断了（{self.path}）")
        count = size // RECORD_BYTES
        done = 0
        while done < count:
            take = min(_CHUNK_RECORDS, count - done)
            raw = self._read_at(done * RECORD_BYTES, take * RECORD_BYTES)
            if len(raw) != take * RECORD_BYTES:
                raise ValueError(
                    f"边段读到 {len(raw)} 字节，按大小算这一段有 {count} 条记录、"
                    f"应该读到 {take * RECORD_BYTES} 字节（{self.path}）")
            for i in range(take):
                src, dst, kind = RECORD.unpack_from(raw, i * RECORD_BYTES)
                edge_id = done + i
                seen = self._identity.get((src, dst))
                if seen is not None:
                    raise ValueError(
                        f"边段的第 {edge_id + 1} 条记录（边号 {edge_id}）与边号 {seen[0]} "
                        f"的端点相同：({src}, {dst})——一条边只能有一条记录（I-MODEL）。"
                        f"两条记录会让邻接里出现两条同样的边，而查询不报错"
                        f"（{self.path}）")
                self._identity[(src, dst)] = (edge_id, kind)
            done += take

    def _read_at(self, start: int, n_bytes: int) -> bytes:
        """从 `start` 起**尽力**读 n_bytes，返回真读到的（**可能短，本函数不判断**）。

        判短的两处刻意留在调用方：`_scan`（打开时）与 `edge_at`（读取时）看到的是
        两件不同的事——"打开时文件就短了"与"打开之后文件被外部截断"，错误信息也不同。
        """
        self._fh.seek(start)
        chunks: list[bytes] = []
        remaining = n_bytes
        while remaining > 0:
            chunk = self._fh.read(remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    # ------------------------------------------------------------ 写

    def add_edge(self, src: int, dst: int, *, kind: int = 0) -> int:
        """加一条边，返回它的边号（= 记录号）。**同一条边写第二遍是幂等的**。

        边段里的一行就是一条边（spec §4.4），而一条边的身份是它的端点对
        `(src, dst)`——真数据里 `follows` 的主键就是这一对。所以：

        - 同一个端点对 + 同一个 `kind` ⇒ **什么都不写**，返回原来的边号
          （写第二遍是"重复导入"这类批量路径的常态，多存一条会让邻接里多一条边）
        - 同一个端点对 + 不同的 `kind` ⇒ **当场报错**：一条边只有一个 kind，
          静默覆盖会让"这条边是什么关系"悄悄变成另一个意思
        """
        self._require_open()
        if self._sealed:
            raise ValueError(
                f"这一段已经封存（派生结构在盘上：{self.out_path.name} / "
                f"{self.in_path.name}）——再追加会让封存时建好的 CSR 与边段不再相符，"
                f"而那种不一致不报错，只让邻接少几条边。要接着加边请开一个新段")
        s = checked_i64(checked_int(src, where="边的起点"), where="边的起点")
        d = checked_i64(checked_int(dst, where="边的终点"), where="边的终点")
        k = self._kind_of(kind)
        existing = self._identity.get((s, d))
        if existing is not None:
            edge_id, old_kind = existing
            if old_kind != k:
                raise ValueError(
                    f"边 ({s}, {d}) 已经存在（边号 {edge_id}），它的 kind 是 {old_kind}，"
                    f"现在要给同一对端点写 kind={k}——一条边只能有一个 kind，"
                    f"静默覆盖会让『这条边是什么关系』悄悄变成另一个意思")
            return edge_id

        blob = RECORD.pack(s, d, k)         # 先打包：范围/类型的问题在这里就报
        self._fh.seek(0, os.SEEK_END)
        self._fh.write(blob)
        self._fh.flush()
        edge_id = self.edge_count - 1       # 边号来自盘上的事实（写完之后文件长了一条）
        self._identity[(s, d)] = (edge_id, k)
        return edge_id

    @staticmethod
    def _kind_of(kind) -> int:
        """`kind` 是 u8：`None`、`bool`、非整数、越界**都当场报错**。"""
        value = checked_int(kind, where="边的 kind")
        if not 0 <= value <= KIND_MAX:
            raise ValueError(
                f"边的 kind 必须落在 0…{KIND_MAX}（记录里它是一个 u8），收到 {value}")
        return value

    # ------------------------------------------------------------ 封存与派生结构

    def seal(self) -> int:
        """封存：从边段重建两套 CSR 并落盘，之后不许再加边。返回条目数（出 + 入）。

        封存两次是**幂等**的：重建本身幂等，而"封存"的语义是"这一段不再变"，
        重复一次不改变任何事。
        """
        written = self.rebuild_csr()
        self._sealed = True
        return written

    def rebuild_csr(self) -> int:
        """从**边段文件**重建两套 CSR 并落盘，返回条目数（出 + 入）。

        事实来源是边段（spec §5.3），所以这里是**逐条读记录**，不是从内存里的端点表
        拼一份：内存表只服务写路径的幂等，而"CSR 能从边段重建"这句话要真的成立
        （`test_the_csr_is_rebuilt_from_the_edge_segment_file_not_from_memory`）。
        """
        self._require_open()
        out_entries: list[tuple[int, int]] = []
        in_entries: list[tuple[int, int]] = []
        nodes: set[int] = set()
        for edge_id in range(self.edge_count):
            edge = self.edge_at(edge_id)
            nodes.add(edge.src)
            nodes.add(edge.dst)
            out_entries.append((edge.src, edge_id))
            in_entries.append((edge.dst, edge_id))
        out = CSR(nodes, out_entries)
        into = CSR(nodes, in_entries)
        self._write_csr(self.out_path, out)
        self._write_csr(self.in_path, into)
        self._out, self._in = out, into
        return out.n_entries + into.n_entries

    @staticmethod
    def _write_csr(path: Path, csr: CSR) -> None:
        """派生结构一律"先写 `.tmp` 再 `os.replace`"（与向量段的 `.ids` 同一个写法）。

        崩在 `replace` 之前 ⇒ 盘上只多一个没人读的 `.tmp`；`replace` 之后 ⇒ 这一份
        一整份可见。**绝不出现"半个 CSR 被当成完整的读"**（半份的 offsets 会让
        二分查找返回错误区间，而那是静默的）。
        """
        temporary = Path(path).with_name(Path(path).name + TEMP_SUFFIX)
        try:
            with open(temporary, "wb") as handle:
                handle.write(csr.to_bytes())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    @property
    def has_csr(self) -> bool:
        """两份 CSR **都在盘上**。

        只在一份时（崩在两次 `os.replace` 之间）为假，但查询仍然对——按方向各自
        退回扫边段；而"这一段封存过"的判据是**或**，所以那种半份状态也不许再追加。
        """
        return self.out_path.is_file() and self.in_path.is_file()

    @property
    def sealed(self) -> bool:
        """这一段是不是已封存（盘上有派生结构，或者本进程里 `seal()` 过）。"""
        return self._sealed

    def _csr_for_read(self, direction: str) -> CSR | None:
        """**读路径**：有就解出来用，没有就返回 `None`（读路径绝不顺手构建）。

        顺手构建的后果不是报错，是"删掉派生结构"这件事**观测不到**——CSR 一查就在，
        于是"CSR 是派生的"这条判据变成恒真。
        """
        cached = self._out if direction == "out" else self._in
        if cached is not None:
            return cached
        path = self.out_path if direction == "out" else self.in_path
        if not path.is_file():
            return None
        csr = CSR.from_bytes(path.read_bytes(), where=path.name)
        if direction == "out":
            self._out = csr
        else:
            self._in = csr
        return csr

    def drop_csr_for_test(self) -> None:
        """**只为判据存在**：删掉两份 CSR 文件，并清掉内存里那一份（边段一个字节不动）。

        名字里带 `for_test` 是刻意的——它是一个测试钩子，不是一个 API。
        **清内存那一半是关键**：只删文件的话，内存里的 CSR 还在，
        于是"删掉派生结构之后取数动作变多"会被内存挡掉，判据恒真。
        删完之后读仍然正确（退回扫边段），`rebuild_csr()` 会把它重建出来。
        """
        self._out = None
        self._in = None
        for path in (self.out_path, self.in_path):
            path.unlink(missing_ok=True)

    # ------------------------------------------------------------ 读

    def out_neighbors(self, node: int) -> list[int]:
        """`node` 的出邻居。**CSR 在就用 CSR，不在就扫边段**——两条路逐条相同。

        退回扫边段不是"兜底逻辑"：CSR 是派生结构，删掉它（重建之前）数据照样要读得
        出来。差别只在取数动作的多少，那个差别在 `edge_reads` 上看得见。
        """
        return self._neighbors(node, "out")

    def in_neighbors(self, node: int) -> list[int]:
        """`node` 的入邻居。**与出邻接是两份各自按一端排序的索引**，不是同一份。"""
        return self._neighbors(node, "in")

    def _neighbors(self, node: int, direction: str) -> list[int]:
        """两个方向的**唯一**实现——差别只有"按哪一端做键"与"取哪一端"。

        写成两条各写一遍的代码，就是"两边迟早分叉"的现场（出邻接按 dst 排、
        入邻接抄漏了一个字按 src 排，而结果看起来只是"某些节点少几条"）。
        """
        side = "出" if direction == "out" else "入"
        value = checked_i64(checked_int(node, where=f"{side}邻居查询的节点"),
                            where=f"{side}邻居查询的节点")
        csr = self._csr_for_read(direction)
        if csr is None:
            self.csr_fallbacks += 1
            if direction == "out":
                return [edge.dst for edge in self.edge_records() if edge.src == value]
            return [edge.src for edge in self.edge_records() if edge.dst == value]
        self.csr_lookups += 1
        if direction == "out":
            return [self.edge_at(edge_id).dst for edge_id in csr.of(value)]
        return [self.edge_at(edge_id).src for edge_id in csr.of(value)]

    def edge_at(self, edge_id: int) -> Edge:
        """读一条边记录。**一次调用算一次取数动作**（`edge_reads` 的判据就在这里）。

        越界当场报（不回绕、不返回一条别的边）：回绕会让"边号算错"看起来像
        "那是一条真实的边"。
        """
        self._require_open()
        value = checked_int(edge_id, where="边号")
        count = self.edge_count
        if not 0 <= value < count:
            raise IndexError(f"边号越界：{value}（这一段共 {count} 条边记录）")
        self.edge_reads += 1
        raw = self._read_at(value * RECORD_BYTES, RECORD_BYTES)
        if len(raw) != RECORD_BYTES:
            raise ValueError(
                f"边段的第 {value + 1} 条记录（边号 {value}）只读到 {len(raw)} 字节——"
                f"打开之后文件被外部截断了（{self.path}）")
        src, dst, kind = RECORD.unpack(raw)
        return Edge(edge_id=value, src=src, dst=dst, kind=kind)

    def edge_records(self) -> list[Edge]:
        """全部边记录（按边号升序）。**逐条从边段读**，不查任何内存表。"""
        return [self.edge_at(edge_id) for edge_id in range(self.edge_count)]

    @property
    def edge_set(self) -> set[tuple[int, int]]:
        """全部端点对 `(src, dst)`。边段是事实来源，所以它也是逐个读记录算出来的。"""
        return {edge.pair for edge in self.edge_records()}

    # ------------------------------------------------------------ 元信息与生命周期

    @property
    def edge_count(self) -> int:
        """边段里的**记录数**（= 去重后的边数）。**从文件大小算**，不是内存里的计数。

        一个把边存两份的实现，查询结果**全对**、只有这个数会翻倍；而一个"从内存集合
        数出来"的实现在盘上真写了两份时**照样报对**。所以这个数只能来自文件。
        """
        self._require_open()
        return os.fstat(self._fh.fileno()).st_size // RECORD_BYTES

    def fsync(self) -> None:
        """把已写的边记录压到盘上（CSR 在写它们的时候各自 fsync 过）。"""
        self._require_open()
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        """落盘后关闭句柄（幂等）。"""
        if self._closed:
            return
        try:
            self.fsync()
        finally:
            self._fh.close()
            self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            raise ValueError("图段已关闭（要接着读写请重新打开）")

    def __len__(self) -> int:
        """边段里的记录数（与 `edge_count` 同一个读数）。"""
        return self.edge_count

    def __enter__(self) -> "GraphSegment":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

```

- [ ] **Step 3-5: 跑测试、变异、提交**

| 变异 | 该被哪条用例杀 | 实测 |
|---|---|---|
| `add_edge` 同时往 out 和 in 各存一份**边记录** | `test_each_edge_is_stored_exactly_once` | **杀**（M02：边数从 4 变 8） |
| `in_neighbors` 返回 `out_neighbors` | `test_both_directions_work_and_are_reverses_of_each_other` | **杀**（M14；反图那条也一起红） |
| CSR 的 `offsets` 用 `sorted(set(...))` 丢掉重复邻居 | `test_the_csr_matches_the_edge_segment_row_by_row` | **杀不掉，而且是等价变异**：本实现按 spec 存**边号**（同一个节点下的边号不可能重复——构造时就拒重复条目），计划那个夹具里也没有重复邻居，所以那行变异的对象不存在（M46 实测 SURVIVED，见 G109） |
| 缺边的节点返回 `[0]` 而不是 `[]` | `test_a_node_with_no_edges_is_not_invented` | **杀**（M33：把未知节点夹到最后一个节点，`out_neighbors(999)` 于是返回 `[1, 2]`） |
| **其余 42 条变异体**（判据 1/2/3 的每一个错法：一条边写两份 / `edge_count` 从内存数 / 入邻接按 `src` 建 / 只写一份 CSR / 读路径顺手重建 / CSR 不在时当空索引 / 边号越界回绕 / 短读补零 / `kind` 回绕 / `bool` 当 0/1 / 破截断 / 破 CSR 文件……） | 逐条见 `scripts/mutation_line5_task6_graph_segment.py` 里的表 | **46 条变异里 45 条杀、1 条等价变异（M46）存活；2 条反向 canary 存活**。第一轮有一条 `CANARY-FAILED`：M31 那个变异体只替换了 `raise` 的头两行、剩下的 f-string 编不过——**"变异真的被加载"这道闸当场把它挡下来了**，改好变异体之后就杀 |

```bash
git add src/sentidb/storage/graph_segment.py src/sentidb/storage/csr.py tests/test_graph_segment.py scripts/mutation_line5_task6_graph_segment.py
git commit -m "feat(storage): 图段与双向 CSR（边只存一份，邻接是封存时构建的派生索引）"
```

---

## Task 7: 图遍历与递归

**Files:** `src/sentidb/graph/__init__.py`（新）、`src/sentidb/graph/traverse.py`（新）、
`tests/test_traverse.py`（新）、`scripts/mutation_line5_task7_traverse.py`（新，计划原文漏了它——
与 Task 1–6 一致，见 G109 推论 5）

**全仓库目前零条图遍历**（已核实：没有递归 CTE、没有 BFS/DFS、没有任何多跳查询）。这一条要让它有。

> ## ⚠️ 本节下面的样例**两条判据是错的、一条恒真、一处空转、一处互相矛盾**（已实施完毕并**就地改正**，见 **G110**）
>
> 把下面 Step 1 那 7 条用例**逐字**抽出来、跑在 Step 2 的实现上（`_scratch/plan_task7_original.py`）：
> **`5 passed / 2 failed`**。两处红都是计划自己的问题：
>
> 1. **`_sqlite_hops` 与 `bfs` 数的不是同一个量。** SQLite 那条
>    `COUNT(DISTINCT uid) GROUP BY hop` 数的是"长度**恰好** k 步的终点"——`UNION` 按
>    `(uid, hop)` 去重，所以同一个节点可以在好几跳里各数一次，环回到起点时起点也会再现。
>    而 Step 2 的 `bfs` 数的是"**第一次**到达的那一跳"。**真数据上两个量对不上**：
>    计划原样 **40 / 1,143 / 80**，`bfs` **40 / 1,141 / 0**（差 82 个计数）。
>    "第 2 跳多两个、第 3 跳 80 个全在第 1/2 跳就到过了"——正是本计划自己警告过的
>    "互相抵消"，只不过它在真数据上**真的发生了**，而计划把那一组当成了验收读数。
>    对拍真值改成"每个 uid 取 `MIN(hop)`、并排掉起点"。
> 2. **`test_an_isolated_node_reaches_nothing` 和 Step 2 的 docstring 互相矛盾**：
>    docstring 写"`hop` 键保证 `0..depth` 都在（不可达就是空集）"，而那条用例要
>    `bfs(g, 4, depth=3) == {0: {4}}`。按 docstring 来（用例已改成四个键都在）。
> 3. **"去掉 visited 会挂死"是错的**：`depth` 已经把循环界住了。实测：把"去掉 visited"
>    的变异体装上去，`test_a_cycle_terminates` **照样绿**（`set().union(*got.values())`
>    依旧等于 `{0,1,2,3}`）——**那行变异配错了用例**。钉它的必须是"一个节点只属于一层"、
>    "第 4 跳起必须为空"、"每个节点只被 `out_neighbors` 查一次"这三条直接读数。
> 4. **早停那三行是空转的**：`if not nxt: 补空键 + break` 删掉之后，`out_neighbors` 的
>    调用序列与返回的键集合**逐字节相同**（空的 frontier 自己就把后面的键补满了）。
>    一段"看起来在做事、其实谁都不需要"的分支，按 spec §1.2 的口径删掉。
> 5. **"遍历真的分层发生了"计划里没有任何判据**（这一条最要紧）：一个"先把全部可达扫
>    一遍、再按层切分"的实现给出的**层集合逐条相同**，计划那 7 条对它**全绿**（实测）。
>    本 Task 用一个记录每次 `out_neighbors` 调用的替身把它变成可观测的：`depth=1` 时
>    除起点一个节点都不许碰、孤立节点不许被碰、每个节点只许碰一次、碰的顺序必须一层一层
>    （节点号与层序**不一致**的夹具）。
> 6. 计划没写的两处：负数/非整数的 `depth` 那段 `raise` **一条用例都没有**（"没被调用的
>    代码要有直接用例"）；`max_depth` 为负数时**静默返回 `None`**，与 `depth` 的"当场报错"
>    不一致（`None` 与"没有路"混成同一个答案，对调用方是两件事）。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_traverse.py
"""图遍历。

**真值来自 SQLite 的递归 CTE**（spec §11 原则 4）——它是**独立实现**，
不是本模块的另一种调法。拿自己当自己只能证明"两条路一样错"。

⚠️ 对拍真值数的是**最短距离分层**（每个 uid 取 `MIN(hop)`、排掉起点），
不是 `COUNT(DISTINCT uid)`——后者数的是"恰好 k 步可达"，两者在真数据上差 82 个计数
（40/1143/80 vs 40/1141/0，见 G110 现象一；**这是 2026-10-01 扩数据之前的读数**，扩数据后是 40/1143/119 vs 40/1141/36 —— 「两个量不同源」没变，变的是规模）。两条查询都留着：`_sqlite_exact_hops`
专门用来证明这两个量不是一回事。
"""
import sqlite3
import pytest
from sentidb.graph.traverse import bfs, shortest_path
from sentidb.storage.graph_segment import GraphSegment

# 一个有环的小图：0→1, 0→2, 1→2, 2→3, 3→0（环），4 孤立
EDGES = [(0, 1), (0, 2), (1, 2), (2, 3), (3, 0)]


@pytest.fixture
def g(tmp_path):
    s = GraphSegment(tmp_path / "g.edges", create=True)
    for a, b in EDGES:
        s.add_edge(a, b, kind=0)
    s.seal()
    yield s
    s.close()


class RecordingGraph:
    """把邻接表包一层，**按顺序记下每一次 `out_neighbors` 调用**。

    这是"遍历真的分层发生了"的可观测形式：一个"先把全部可达算完、再按层切分"的实现
    给出的层集合与真 BFS **一模一样**（G110 现象二），只有"碰了哪些节点、按什么顺序碰、
    有没有多碰"能把它们分开。
    """

    def __init__(self, edges, *, nodes=()):
        self.adj = {node: [] for node in nodes}
        for a, b in edges:
            self.adj.setdefault(a, []).append(b)
        self.calls = []

    def out_neighbors(self, node):
        self.calls.append(node)
        return list(self.adj.get(node, []))


def _cte(table, src, dst):
    return f"""
    WITH RECURSIVE reach(uid, hop) AS (
        SELECT {dst}, 1 FROM {table} WHERE {src} = ?
        UNION
        SELECT e.{dst}, r.hop + 1 FROM {table} e JOIN reach r ON e.{src} = r.uid
        WHERE r.hop < ?
    )"""


def _sqlite_layers(con, table, start, depth, *, src="src", dst="dst"):
    """**对拍真值**：每个节点第一次可达的那一跳（= 最短距离），起点不算。"""
    rows = con.execute(
        _cte(table, src, dst)
        + "SELECT uid, MIN(hop) FROM reach WHERE uid <> ? GROUP BY uid",
        (start, depth, start)).fetchall()
    layers = {}
    for uid, hop in rows:
        layers.setdefault(hop, set()).add(uid)
    return layers


def _sqlite_exact_hops(con, table, start, depth, *, src="src", dst="dst"):
    """计划原来那条：长度**恰好** k 步的终点个数。留着当反例。"""
    rows = con.execute(
        _cte(table, src, dst)
        + "SELECT hop, COUNT(DISTINCT uid) FROM reach GROUP BY hop ORDER BY hop",
        (start, depth)).fetchall()
    return dict(rows)


def test_it_agrees_with_sqlite_recursive_cte_hop_by_hop(g):
    """**逐跳相同**，不是"总数相同"——比的是集合，失败信息里带上第几跳。

    只对总数的话，"第 2 跳多一个、第 3 跳少一个"这种错会被抵消掉：真数据上就
    真的抵消掉过一次（G110）。
    """
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE e(src INT, dst INT)")
    con.executemany("INSERT INTO e VALUES(?,?)", EDGES)
    want = _sqlite_layers(con, "e", 0, 3)
    con.close()
    got = bfs(g, 0, depth=3)
    for hop in (1, 2, 3):
        assert got[hop] == want.get(hop, set()), f"第 {hop} 跳的可达集与 SQLite 不一致"


def test_the_newly_reached_layers_are_not_the_exactly_k_step_nodes(g):
    """计划的查询与 `bfs` 数的**不是同一个量**——这条把这件事钉住。"""
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE e(src INT, dst INT)")
    con.executemany("INSERT INTO e VALUES(?,?)", EDGES)
    exact = _sqlite_exact_hops(con, "e", 0, 3)
    con.close()
    got = bfs(g, 0, depth=3)
    assert exact == {1: 2, 2: 2, 3: 2}          # 恰好 k 步：起点在第 3 跳再现
    assert {hop: len(got[hop]) for hop in (1, 2, 3)} == {1: 2, 2: 1, 3: 0}


def test_the_walk_is_layered_and_only_touches_the_frontier():
    """**遍历真的分层发生了**（计划缺的就是这一条）。

    记录每次 `out_neighbors` 调用。图是 0→5→3→1（节点号与层序**不一致**，
    "按节点号扫一遍全图"的实现会露马脚），节点 2 完全没有边。
    """
    rec = RecordingGraph([(0, 5), (5, 3), (3, 1)], nodes=[0, 1, 2, 3, 5])
    assert bfs(rec, 0, depth=4) == {0: {0}, 1: {5}, 2: {3}, 3: {1}, 4: set()}
    assert rec.calls == [0, 5, 3, 1], "应当一层一层地碰"
    assert len(rec.calls) == len(set(rec.calls)), "同一个节点只能被查一次"
    assert 2 not in rec.calls, "孤立节点不该被碰到"


def test_it_stops_at_the_depth_budget_instead_of_walking_the_whole_graph():
    """`depth` 是**预算**：深度之外的节点一个都不许多碰。

    "先把全部可达算完、再按层切分"的实现给出的层与真 BFS 相同，只有这里现形。
    """
    rec = RecordingGraph([(0, 5), (5, 3), (3, 1)], nodes=[0, 1, 2, 3, 5])
    assert bfs(rec, 0, depth=1) == {0: {0}, 1: {5}}
    assert rec.calls == [0], "`depth=1` 只该碰起点"


def test_depth_zero_is_just_the_start(g):
    assert bfs(g, 0, depth=0) == {0: {0}}


def test_depth_one_is_the_direct_neighbours(g):
    assert bfs(g, 0, depth=1)[1] == {1, 2}


def test_a_cycle_terminates(g):
    """图里有 0→1→2→3→0，`depth=50` 必须**终止**并给出正确答案。

    ⚠️ 这一条**挡不住"去掉 visited"**（depth 已经把循环界住了，见 G110 现象三）：
    钉它的是下面第二、三句。
    """
    got = bfs(g, 0, depth=50)
    assert set().union(*got.values()) == {0, 1, 2, 3}
    assert set(got) == set(range(51)), "每一跳都要有键（不可达就是空集）"
    assert all(got[hop] == set() for hop in range(4, 51)), "到过的节点不许再现"


def test_a_node_belongs_to_exactly_one_layer(g):
    """**每个节点只属于一层**——`seen` 集合的直接读数。"""
    got = bfs(g, 0, depth=50)
    placed = [node for nodes in got.values() for node in nodes]
    assert sorted(placed) == [0, 1, 2, 3]


def test_an_isolated_node_reaches_nothing(g):
    """⚠️ 计划原文这里是 `== {0: {4}}`，与 Step 2 的"键 0..depth 都在"矛盾。"""
    assert bfs(g, 4, depth=3) == {0: {4}, 1: set(), 2: set(), 3: set()}


def test_a_negative_depth_is_refused(g):
    with pytest.raises(ValueError, match="负数：-1"):
        bfs(g, 0, depth=-1)


def test_a_missing_depth_is_refused_as_a_missing_value(g):
    """`None` 是"没有这个值"，不是"类型不对"（仓库规矩第 2 条）。"""
    with pytest.raises(ValueError, match="depth不能是 None"):
        bfs(g, 0, depth=None)


def test_shortest_path_on_the_cycle(g):
    assert shortest_path(g, 0, 3, max_depth=10) == [0, 2, 3]


def test_shortest_path_reports_none_not_an_exception(g):
    """不可达返回 `None`，**不是抛异常**——调用方要能区分"没有路"与"出错了"。"""
    assert shortest_path(g, 4, 0, max_depth=10) is None


def test_shortest_path_from_a_node_to_itself_is_the_trivial_path(g):
    assert shortest_path(g, 4, 4, max_depth=10) == [4]


def test_a_negative_max_depth_is_refused(g):
    """与 `depth` 同一处校验：静默返回 `None` 会与"没有路"混成同一个答案。"""
    with pytest.raises(ValueError, match="负数：-1"):
        shortest_path(g, 0, 3, max_depth=-1)
```

- [ ] **Step 2: 实现**

```python
# src/sentidb/graph/traverse.py
"""图遍历与递归。

## 为什么真值要用 SQLite 的递归 CTE

spec §11 原则 4：真值必须来自**独立实现**。SQLite 的 `WITH RECURSIVE`
是与本模块完全无关的一套代码——它算错的可能性与本模块算错的可能性不重叠。

拿本模块的另一种调法当真值（比如"再写一个 DFS 版本互相对拍"）只能证明
**两条路一样错**，而这个项目为此付过代价。

## 本模块数的是"第一次到达的那一跳"

`levels[k]` = 最短距离恰好是 k 的节点（起点只在第 0 跳）。**不是**"长度恰好 k 步
能到的节点"——后者在真数据上给出 1/40/1143/80，前者给出 1/40/1141/0（G110；**这是 2026-10-01 扩数据之前的读数**，扩数据后是 40/1143/119 vs 40/1141/36 —— 「两个量不同源」没变，变的是规模）。

## 一条实现上的硬要求：`seen` 集合

关注图里有环（实测数据里就有），所以每一跳都要问"这个邻居是不是已经到过"。
但**"没有 seen 会挂死"是错的**：`depth` 已经把循环界住了。钉住 seen 的是
"一个节点只能属于一层"与"每个节点只被 `out_neighbors` 查一次"两条读数（G110 现象三）。
"""
from __future__ import annotations

from collections import deque

from sentidb.storage.csr import checked_i64, checked_int


def _checked_hops(value, *, where: str) -> int:
    """`None`、`bool`、非整数、负数**都当场报错**（仓库规矩第 2 条）。"""
    if value is None:
        raise ValueError(f"{where}不能是 None（None 不是 0，也不是一个合法的跳数）")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}必须是整数，收到 {type(value).__name__}：{value!r}")
    if value < 0:
        raise ValueError(f"{where}不能是负数：{value}")
    return value


def _checked_node(value, *, where: str) -> int:
    """节点号与边记录的端点是同一个取值范围（i64），校验只写一处。"""
    return checked_i64(checked_int(value, where=where), where=where)


def bfs(graph, start: int, *, depth: int) -> dict[int, set[int]]:
    """从 `start` 出发，返回到每一跳为止**新可达**的节点集合。

    返回 `{0: {start}, 1: {...}, ...}`，`hop` 键保证 `0..depth` 都在
    （不可达就是空集），这样调用方不必判 `KeyError`。

    `frontier` 与 `discovered` 都是**列表**（发现顺序 = `out_neighbors` 的返回顺序
    = 边号顺序），所以遍历顺序由接口定下来，不靠 `set` 的迭代顺序。
    """
    start = _checked_node(start, where="遍历的起点")
    depth = _checked_hops(depth, where="depth")
    levels: dict[int, set[int]] = {0: {start}}
    seen = {start}
    frontier = [start]
    for hop in range(1, depth + 1):
        discovered: list[int] = []
        for node in frontier:
            for neighbour in graph.out_neighbors(node):
                if neighbour in seen:
                    continue
                seen.add(neighbour)
                discovered.append(neighbour)
        levels[hop] = set(discovered)
        # 一跳空了之后 frontier 就是空的：后面每一跳自然都是空集。**不需要**"补空键 +
        # break"那段分支（计划样例里的那段实测是空转的：删掉它读数逐字节相同）。
        frontier = discovered
    return levels


def shortest_path(graph, src: int, dst: int, *, max_depth: int) -> list[int] | None:
    """BFS 最短路（按跳数）。不可达返回 `None`（**不是抛异常**——调用方要能区分
    "没有路"与"出错了"）。`max_depth` 是允许的最大跳数；负数当场报错（静默返回
    `None` 会与"没有路"混成同一个答案）。"""
    src = _checked_node(src, where="最短路的起点")
    dst = _checked_node(dst, where="最短路的终点")
    max_depth = _checked_hops(max_depth, where="max_depth")
    if src == dst:
        return [src]
    prev: dict[int, int] = {}
    seen = {src}
    q = deque([(src, 0)])
    while q:
        node, d = q.popleft()
        if d >= max_depth:
            continue
        for nb in graph.out_neighbors(node):
            if nb in seen:
                continue
            seen.add(nb)
            prev[nb] = node
            if nb == dst:
                path = [dst]
                while path[-1] != src:
                    path.append(prev[path[-1]])
                path.reverse()               # ⚠️ `list.reverse()` 返回 None——
                return path                  #    写成 `return path.reverse()` 会返回 None
            q.append((nb, d + 1))
    return None
```

- [ ] **Step 3-5: 跑测试、变异、提交**

| 变异 | 该被哪条用例杀 |
|---|---|
| 去掉 `seen` 的去重**更新**（层的语义变成"恰好 k 步"） | `test_a_node_belongs_to_exactly_one_layer`（⚠️ **不是** `test_a_cycle_terminates`：实测那条照样绿，见 G110 现象三） |
| 干脆不查 `seen`（层内重复 + 重复展开） | 同上 + `test_a_cycle_terminates` 新增的"第 4 跳起必须为空" |
| **先扫一遍全部可达、再按层切分**（层逐条相同） | `test_it_stops_at_the_depth_budget_instead_of_walking_the_whole_graph` + `test_the_walk_is_layered_and_only_touches_the_frontier` |
| 每跳只记"累计可达"而不是"本跳新增" | `test_it_agrees_with_sqlite_recursive_cte_hop_by_hop`（⚠️ 真值必须是 `MIN(hop)` 那一份：计划原来那条 `COUNT(DISTINCT uid)` 数的是另一个量） |
| `depth=0` 返回 `{}` | `test_depth_zero_is_just_the_start` |
| 空跳之后不再补键（字典少几个键） | `test_a_cycle_terminates` 的 `set(got) == set(range(51))` |
| `depth` 负数/非整数不报错 | 两条校验用例（计划原文那段 `raise` 原来**一条用例都没有**） |
| `max_depth` 负数不报错（静默返回 `None`） | `test_a_negative_max_depth_is_refused` |
| 最短路忽略 `max_depth` / 队列换成栈 / 不反转路径 / 不记前驱 | `test_shortest_path_respects_max_depth`、`test_shortest_path_finds_the_shortest_not_just_a_path`、`test_shortest_path_on_the_cycle` |
| 不可达时抛 `ValueError` | `test_shortest_path_reports_none_not_an_exception` |

**真数据验收**（`data/relational.db`，从种子 `c329b6c2…` 出发，出度 40）：
逐跳必须与同一份库上的递归 CTE **逐跳逐条相同**。读数（`_scratch/probe_task7_traverse.py` 实测）：

| 起点 c329b6c2…（4,115 条边） | 1 跳 | 2 跳 | 3 跳 | 去重合计 |
|---|---|---|---|---|
| 计划原样那条查询（长度**恰好** k 步） | 40 | 1,143 | 80 | 1,263（有 82 个重复计数） |
| **`bfs` / `MIN(hop)` 那份真值**（验收读数） | **40** | **1,141** | **0** | **1,181** |

⚠️ 计划原文写"逐跳必须是 1 跳 40 / 2 跳 1,143 / 3 跳 80（已实测）"——那组数是**上表第一行**
（`COUNT(DISTINCT uid)`）算出来的，与 Step 2 的 `bfs` **不是同一个量**（G110 现象一）。
`bfs` 的验收读数是**第二行**；两者都要在用例里钉住，免得再被当成一回事。

```bash
git add src/sentidb/graph/traverse.py tests/test_traverse.py
git commit -m "feat(graph): 图遍历与最短路（真值取 SQLite 递归 CTE，逐跳对拍）"
```

---

## Task 8: I-MODEL 不变量与校验

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_i_model.py`（新）、
`scripts/mutation_line5_task8_i_model.py`（新，计划原文漏了它——与 Task 1–7 一致，见 G109 推论 5）

> ## ⚠️ 本节下面的样例**跑不起来，而且它自己的两条判据互相矛盾**（已实施完毕并**就地改正**，见 **G111**）
>
> 1. **`s.put(key, row=…, vector=…)` / `s.drop_vector_projection_for_test(k)` / `s._has_vector(k)`
>    都是 Task 9 才落的接口**（"一次 `put()` 落三个投影"的统一提交），而 Task 8 排在它前面——
>    按原文写，第一条用例就红在 `AttributeError` 上，而不是红在断言上。
> 2. **`_has_row` / `_row_keys` / `_vector_keys` / `_graph_keys` / `_has_graph` 这五个私有名
>    计划里从没写过定义**；而 `if not self._has_graph(k): missing.append("graph")` 会把
>    **每一条实体**都报成缺图投影 ⇒ `test_a_clean_store_has_every_projection` 永远红
>    （它要的是 `report.ok`）。真值是：**只有 `follow` 那种既没有行、又不可向量化的实体
>    才有图投影**（由 `identity.HAS_ROW` / `VECTORIZABLE` 推出来）。
> 3. **判据表第 3 行杀不掉**："`verify(key)` 忽略参数"挂在
>    `test_a_single_entity_can_be_verified` 上，而那条夹具里全库只有一条实体——
>    "全库有缺口"这个前提永远不成立（G104/G105 那两条"配错用例"的同一类）。
> 4. **计划里没有一条判据能杀"报得太多"**（把所有实体都报成缺投影）：干净库那条用的是
>    `put(row+vector)`，按第 2 点它本来就红。两头都没钉住。
> 5. **I-MODEL 的第二句没人管**："封存段的派生结构与事实来源逐条相符"（关系侧的索引、
>    图侧的 CSR——G109 推论 2 明确把它留给 Task 8）在计划的样例里**一条判据都没有**。
>
> 实际交付：**可插拔的投影协议**（`name` / `kinds()` / `keys()` / `contains()`）+ 内置的行投影 +
> 派生结构逐条对拍 + `unverified`（"今天验不了的是什么"显式说出来，不静默）。读数见 **G111**。

spec §6 那条脊椎：

> **I-MODEL：每个可向量化实体在向量模型里恰好一行；每个有关系形态的实体在关系模型里恰好一行；每条边恰好一条边记录；封存段的派生结构与事实来源逐条相符。**

- [ ] **Step 1: 写失败测试**

```python
# tests/test_i_model.py   （完整 33 条见仓库；下面是骨架，判据逐字与仓库一致）
"""跨模型不变量（I-MODEL，spec §6）。

**它必须能指出"是哪一条实体、缺哪个投影"**——只回答"检查不通过"的校验
在生产里没有用：装载是批量跑的，一句"不一致"没法定位。

两头都要钉住（G111）：真判据是"**能报出缺口**"那几条（干净库上的 `ok` 对一个
"`gaps` 恒空"的实现恒真），而"**报得太多**"（把所有实体都报成缺投影）同样能让
它们过。所以每条都断**完整的缺口集合**加**正面读数**（`checked` / `projections`）。
"""
import json
from pathlib import Path

import pytest
from sentidb.identity import EntityKey
from sentidb.multimodel import Gap, MultiModelStore


class VectorTable:
    """**校验侧**的向量投影：一行一条 JSON 的实体身份表（读盘上的真字节，不是 mock）。

    生产侧的向量投影读写布局由 Task 9 的 `put()` 落；这里实现的是 Task 8 定的协议
    （`name` / `kinds()` / `keys()` / `contains()`）。删掉一行就少一条键——
    "这条实体没有向量投影"与"校验没看"因此分得开。
    """
    name = "vector"

    def __init__(self, path, kinds=("question", "answer", "article", "pin")):
        self.path = Path(path); self._kinds = frozenset(kinds)

    def kinds(self): return self._kinds
    def _keys(self):
        return {EntityKey(json.loads(line)["kind"], json.loads(line)["src_id"])
                for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()}
    def keys(self): return self._keys()
    def contains(self, key): return key in self._keys()


def write_table(tmp_path, keys):
    """把一份向量投影的身份表写进盘里（= Task 9 的 `put()` 将来要写的那一侧）。"""
    path = tmp_path / "vector.ids"
    path.write_text("".join(json.dumps({"kind": k.kind, "src_id": k.src_id}) + "\n" for k in keys),
                    encoding="utf-8")
    return path


def files_of(path):
    """目录里每个文件的 `(名字, 大小)`——用来断言"校验一个字节都没写"。"""
    return sorted((p.name, p.stat().st_size) for p in Path(path).iterdir() if p.is_file())


@pytest.fixture
def store(tmp_path):
    s = MultiModelStore(tmp_path / "mm"); s.create()
    s.put_row(EntityKey("answer", 1), {"body_text": "一", "voteup_count": 10})
    s.put_row(EntityKey("answer", 2), {"body_text": "二", "voteup_count": 20})
    s.put_row(EntityKey("user", "a" * 32), {"name": "甲", "follower_count": 7})
    yield s
    s.close()


def test_a_clean_store_is_ok_and_reports_what_it_checked(store):
    report = store.verify()
    assert report.ok and report.gaps == () and report.structural == ()
    assert report.checked == 3, "正面读数：一个什么都不看的校验在这里是 0"
    assert report.projections == (("row", 3),)
    assert report.unverified == ("vector",), "没验的必须说出来，不能静默当成没问题"
    assert report.ok and not report.fully_verified


def test_a_user_row_is_not_asked_for_a_vector_projection(store, tmp_path):
    """**"报得太多"那一头**：`user` 不可向量化，不该被要求有向量。"""
    store.attach_projection(VectorTable(write_table(tmp_path, [EntityKey("answer", 1),
                                                               EntityKey("answer", 2)])))
    report = store.verify()
    assert report.gaps == () and report.fully_verified, f"不可向量化的实体被要求有向量：{report}"


def test_a_row_without_a_vector_projection_names_the_entity_and_the_projection(store, tmp_path):
    """**核心判据**：断的是**完整缺口集合**——多报一条在这里同样红。"""
    store.attach_projection(VectorTable(write_table(tmp_path, [EntityKey("answer", 1)])))
    report = store.verify()
    assert report.gaps == (Gap(EntityKey("answer", 2), ("vector",)),)
    assert report.checked == 3 and report.hits("vector") == 1
    assert "answer:2 缺 vector" in str(report)


def test_a_vector_entry_without_a_row_is_reported_as_a_missing_row(store, tmp_path):
    """键集合是**并集**（不是交集）：交集会让只活在向量侧的实体整个消失。"""
    ghost = EntityKey("answer", 99)
    store.attach_projection(VectorTable(write_table(tmp_path, [ghost])))
    report = store.verify()
    assert report.gaps == (Gap(ghost, ("row",)),) and report.checked == 4


def test_a_single_entity_can_be_verified_without_the_rest(store, tmp_path):
    """`verify(key)` 只查那一条：全库有缺口时，另一条必须仍然通过。"""
    store.attach_projection(VectorTable(write_table(tmp_path, [EntityKey("answer", 1)])))
    assert store.verify(EntityKey("answer", 1)).ok
    assert store.verify(EntityKey("answer", 1)).checked == 1
    assert store.verify(EntityKey("answer", 2)).gaps == (
        Gap(EntityKey("answer", 2), ("vector",)),)
    with pytest.raises(ValueError, match="必须是 EntityKey"):
        store.verify("answer:1")


def test_dropping_the_index_files_is_reported_per_entity_and_per_column(store):
    """I-MODEL 第二句（派生结构与事实来源逐条相符）的可观测形式。"""
    store.drop_indexes_for_test()
    before = files_of(store.path)
    report = store.verify()
    assert report.gaps == (
        Gap(EntityKey("answer", 1), ("index:src_id", "index:voteup_count")),
        Gap(EntityKey("answer", 2), ("index:src_id", "index:voteup_count")),
        Gap(EntityKey("user", "a" * 32), ("index:src_id", "index:follower_count")),
    )
    assert files_of(store.path) == before, "校验顺手重建索引的话，这条缺口永远观测不到"
    store.rebuild_indexes()
    assert store.verify().ok, "索引是派生的：重建之后必须重新 ok"


def test_verify_runs_when_the_store_is_opened(tmp_path):
    """校验要能在**打开库时**跑——与线 3 的 I-IDS 同一时机。"""
    s = MultiModelStore(tmp_path / "mm"); s.create()
    s.put_row(EntityKey("answer", 1), {"body_text": "x", "voteup_count": 10})
    s.fsync(); s.close()
    plain = MultiModelStore(tmp_path / "mm")
    assert plain.opened_verify is None, "没要求就不该跑（也不该假装跑过）"
    plain.close()
    again = MultiModelStore(tmp_path / "mm", verify_on_open=True)
    assert again.opened_verify.ok and again.opened_verify.checked == 1
    again.close()
```

- [ ] **Step 2: 实现**

```python
# 追加到 src/sentidb/multimodel.py   （完整正文见仓库；下面是骨架，决定逐字与仓库一致）


def expected_projections(kind) -> tuple[str, ...]:
    """这个 kind 的实体**该有**哪些投影（I-MODEL）。由 `identity` 的两个注册表推出来。

    - `HAS_ROW` ⇒ 必须有 `"row"`
    - `VECTORIZABLE` ⇒ 必须有 `"vector"`
    - 两个都不是（`follow`）⇒ 必须有 `"graph"`

    **`node` 不在表里**（spec §5.3.1）：一个实体"出现在图里"才有节点号，而"出现在图里"
    要读那张 `nodes` 映射段。所以它由 `_unverified()` 显式报成"未验"，不在这里凭空要求
    每一条实体都有节点号。
    """
    resolved = _coerce_kind(kind)
    names: list[str] = []
    if resolved in HAS_ROW:
        names.append(ROW_PROJECTION)          # "row"
    if resolved in VECTORIZABLE:
        names.append("vector")
    if not names:
        names.append("graph")
    return tuple(names)


@dataclass(frozen=True)
class Gap:
    key: EntityKey
    missing: tuple[str, ...]        # "row" / "vector" / "graph" / "index:<列>"

    def __str__(self) -> str:
        return f"{self.key.kind}:{self.key.src_id} 缺 {', '.join(self.missing)}"


@dataclass(frozen=True)
class VerifyReport:
    """三个读数缺一不可：`gaps`（实体级）/ `structural`（派生结构对拍）/ `unverified`。

    `ok` 只管"验过的那些没有缺口"；`fully_verified` 还要求"没有该验而未验的"。
    两者分开是刻意的：`ok` 真而 `fully_verified` 假，意思是**"我没发现问题，但我没有全验"**
    ——这两句话在生产里必须分得开（G111：静默的"验不了"与"验过了、没问题"长得一模一样）。
    """
    gaps: tuple[Gap, ...] = ()
    unverified: tuple[str, ...] = ()
    structural: tuple[str, ...] = ()
    checked: int = 0                                     # 验了几条（正面读数）
    projections: tuple[tuple[str, int], ...] = ()         # 每个投影命中几条（正面读数）

    @property
    def ok(self) -> bool:
        return not self.gaps and not self.structural

    @property
    def fully_verified(self) -> bool:
        return self.ok and not self.unverified


class Projection:
    """一个投影要回答的四件事（鸭子类型）：`name` / `kinds()` / `keys()` / `contains(key)`。

    这是 Task 8 定的**校验侧协议**：投影的读写布局是 Task 9 的 `put()` 的事，
    "怎么被校验"是这里的事。实现方一律读**事实来源**，不从别的投影推。
    """


# 在 MultiModelStore 上加：

    def attach_projection(self, projection) -> None:
        """接一个投影（向量、图…）。行投影内置。**接的时候就把线接对**：
        声明的 kind 必须与 `identity` 的注册表一致，名字不能重复。"""

    def attach_graph_segment(self, segment, *, name: str | None = None) -> None:
        """把图段接进校验（`graph_gaps` 的逐条对拍，G109 推论 2）。"""

    def verify(self, key: EntityKey | None = None) -> VerifyReport:
        """校验 I-MODEL。`key` 给了就只查那一条（单条校验），不给就全库。

        **必须能指出是哪一条实体、缺哪个投影**——只回答"不通过"的校验在批量装载里
        没有用。键集合取**并集**（行投影 ∪ 每个接上来的投影的 `keys()`）：交集会让
        "只在一侧存在的实体"整个消失，而那种缺口恰恰是这条不变量要抓的。

        `structural` 是**整库**的读数，单条校验不做（拿"只扫了一个 kind 的行"去比
        "整棵索引的条目数"会凭空造出缺口）。
        """

    def _live_rows(self) -> dict[EntityKey, list[dict]]:
        """**事实来源那一侧**：逐行扫段（不走主键索引——走索引的话，"索引缺一条"会
        表现成"这条实体没有行"，同一处损坏被报成另一个投影的缺口）。"""

    def _derived_gaps(self, key, rows) -> list[str]:
        """这条实体的行与**派生结构**（B+ 树索引）对得上吗。每一列单独报
        （`index:voteup_count`）：只报"索引有问题"的话，调用方还得自己猜是哪个文件。"""

    def _index_readings(self, live) -> list[str]:
        """全局读数：每棵索引的条目数 vs 行段里"这一列有值"的行数（抓陈旧/重复条目）。"""

    def _unverified(self, providers) -> tuple[str, ...]:
        """这个库该验、但今天没有投影可验的名字（`vector` / `graph` / `node`）。**不静默。**"""


def graph_gaps(segment, *, label: str | None = None) -> tuple[str, ...]:
    """图侧两条读数：**每条边恰好一条边记录** + **两份 CSR 与边段逐条相符**。

    `edge_count`（文件大小）与 `edge_records()`（逐条读同一批记录）**恒等**，
    拿它们互相比是一条恒真的断言——真正独立的两份东西是**边段与 CSR**。
    只比条目数也不够：把一条条目从节点 A 挪到节点 B（总数不变）会让任意查询少一条边
    而**不报错**，所以逐条比每个节点的边号列表。**读盘，不读内存缓存。**
    """
```


- [ ] **Step 3-5: 跑测试、变异、提交**

| 变异 | 该被哪条用例杀 | 计划表里有吗 |
|---|---|---|
| 键集合取**交集**而不是并集 | `test_a_vector_entry_without_a_row_is_reported_as_a_missing_row` | ✅（但计划挂的是"有关系行、没向量"那条——**它挂在交集上也红**，杀不掉这个变异；见 G111） |
| `verify()` 恒返回空报告（`ok` 恒真、`gaps`/`checked` 恒空） | `test_a_row_without_a_vector_projection…` + `test_a_clean_store…`（`checked`/`projections` 那两个正面读数） | ➕（计划那行写"只返回 `ok` 不返回 gaps"，而 `ok` 在真实现里是 `gaps` 的派生属性，那句话落不成一个可跑的变异体） |
| 不看投影声明的 `kinds()`（每条实体都要求有向量） | `test_a_user_row_is_not_asked_for_a_vector_projection` | ➕（**"报得太多"那一头，计划里一条判据都没有**） |
| `verify(key)` 忽略参数、总查全库 | `test_a_single_entity_can_be_verified_without_the_rest`（夹具里全库**有**缺口） | ✅（计划那条夹具全库只有一条实体 ⇒ **恒真、杀不掉**，见 G111） |
| 单条校验也做整库 `structural` | 同上 | ➕ |
| `_unverified` 恒空（"未验"静默） | `test_a_clean_store…`（`unverified == ("vector",)`） | ➕ |
| `_derived_gaps` 恒空（从不看派生结构） | `test_dropping_the_index_files…` | ➕（I-MODEL 第二句，计划一条判据都没有） |
| 条目指向墓碑行 / 指向**另一条实体**的行也算覆盖 | `test_an_index_entry_pointing_at_a_tombstoned_row…` / `…_at_another_entity…` | ➕ |
| `graph_gaps` 恒空（从不看 CSR） | 图侧四条用例 | ➕（G109 推论 2 留给 Task 8 的那条） |
| 只比条目数、不比逐条内容 | `test_a_csr_with_the_right_count_but_the_wrong_entries…` | ➕ |

（**完整的 37 条变异 + 2 条反向 canary 见 `scripts/mutation_line5_task8_i_model.py`**，
实测读数见 G111。）

```bash
git add src/sentidb/multimodel.py tests/test_i_model.py
git commit -m "feat(multimodel): I-MODEL 跨模型不变量（能指名道姓说出哪条实体缺哪个投影）"
```

---

## Task 9: 统一提交 —— 一次 `put()` 落三个投影

**Files:** `src/sentidb/multimodel.py`（改）、`tests/test_unified_commit.py`（新）、
`scripts/mutation_line5_task9_unified_commit.py`（新，计划原文漏了它——与 Task 1–8 一致）

> ## ⚠️ 本节下面的样例**有四处跑不起来、而且核心那条判据对四类错实现恒真**（已实施完毕并**就地改正**，见 **G113**）
>
> 1. **kill 那条判据分不出"写了没提交"与"什么都没写"**：原文只断"没提交的那条不在"，
>    而那对"停顿位置放错（写在写盘之前）"与"根本没走到那一步"的实现**同样成立**。
>    真判据要**两头**：杀之前轮询磁盘（字节长出来了 **且** 提交点还说旧的）确认子进程真的
>    走到了那一刻，杀之后再断"丢掉的正是不多不少那些字节"（`recovered_tails`）。
> 2. **只测了一个方向**："崩在提交前 ⇒ 全不在"对"永远不提交、什么都不留"的实现恒真。
>    **崩在提交之后 ⇒ 全在**这半边缺失，必须补。
> 3. **`_pause_before_commit` 用 `p.wait(timeout=20)` + kill 判断"它还在睡"**：分不出
>    "被杀"与"自己正常结束"（一个把停顿做成空操作的实现在 20 秒内正常返回，代码照样
>    往下走）。动手之前要断言它**还活着**。
> 4. **`"一次目录提交（`SegmentDirectory.commit()`）"在这个模块里落不下来**：
>    `MultiModelStore` 从 Task 5 起就是 `<kind>.rows` + `idx-<表>-<列>.btree` 的固定布局，
>    **它没有段表**。要接那条路得把 Task 5 的存储整个重写成段式，并把 60+ 条断文件名字的
>    既有用例全部改掉。本 Task 实现的是**同一条裁定的另一个落点**：`.tmp` + `os.replace`
>    换一份 `commit.json`（每份追加式投影**已提交的字节长度**）——机制与原子性论证与线 3
>    的 `manifest.json` 一字不差（见模块 docstring 里那一节与 G113 裁定一）。
> 5. **`nodes` 映射段（spec §5.3.1）计划里一步都没有**，而样例的 `put_edge("follow", …)`
>    正是靠它才写得出来（`EntityKey` → i64 节点号没有归属）。G111 裁定五把它推给
>    "Task 9/14"，本 Task 落地（**新增 Step 2b**）。
> 6. **样例断言 `"b" * 32 in s.out_neighbors("a" * 32)`**（裸 id 进、裸 id 出）与
>    spec §5.3.1"**跨模型说话一律用 `EntityKey`**"冲突。裁定：入参两种都收，**返回
>    `EntityKey`**——返回裸 id 会把"这是个用户"这条信息丢掉，而回看图查询的结果正是要
>    回到关系/向量两侧（见 G113 裁定四）。
> 7. **变异表那行"边只写 out 邻接"在这个设计里没有对应物**：边是实体、只存一份
>    （spec §4.4），出/入邻接是同一条记录的两个方向。等价的错法是"`in_neighbors` 直接
>    返回 `out_neighbors`"（G113 裁定五已就地改掉那行）。

spec §4.3：**一次提交 = 一个实体及其全部投影**。"先分别写两个库再对起来"那个顺序是反的。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_unified_commit.py
"""统一提交。**这是整个方案的验收核心。**

现在的向量侧 `import_jsonl` 中途失败会留下 **96/200**（评审实跑读数）——
半库，而且**没有任何东西会报错**。新的路径上不允许出现这种状态。
"""
import json
import os
import subprocess
import sys
import textwrap
import time
import pytest
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore

#: 子进程要自己把工作区的 `src` 塞进 `sys.path`
#: （`pythonpath = ["src"]` 是 pytest 的配置，一个 `python -c` 子进程拿不到它）。
_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


def test_a_failed_put_leaves_no_trace(tmp_path):
    """中途失败（同一进程内）⇒ 该实体的三个投影**全不在**。

    `orphan_tail_bytes() == 0` 是**正面读数**：失败的那一刻盘上不许留"超出提交点"的
    字节。只断 `get_row(...) is None` 的话，"什么都没写"与"写了又截掉"读数一样。
    """
    s = MultiModelStore(tmp_path / "mm"); s.create()
    s.put(EntityKey("answer", 1), row={"body_text": "好"}, vector=[0.1])
    with pytest.raises(RuntimeError):
        s.put(EntityKey("answer", 2), row={"body_text": "坏"}, vector=[0.2],
              _fail_after="row")            # 写完行投影之后炸
    assert s.get_row(EntityKey("answer", 2)) is None
    assert not s._has_vector(EntityKey("answer", 2))
    assert s.orphan_tail_bytes() == 0, "回滚之后盘上还有没提交的字节"
    assert s.verify().ok, f"半成品留下了痕迹：{s.verify()}"
    assert s.get_row(EntityKey("answer", 1)) is not None, "回滚把提交过的一起截了"
    s.close()


def test_a_real_process_kill_leaves_either_all_or_nothing(tmp_path):
    """**真进程 kill**（不是 monkeypatch 异常）⇒ 三投影全在或全不在。

    这个项目把"monkeypatch 异常 ≠ 进程被杀"这条当规矩（线 3 的崩溃演练），
    所以这里也必须真起一个子进程再 kill 它。

    **杀之前先证明它真的走到了"写完了、还没提交"那一刻**（见 G113 裁定二）：
    1. 子进程先把当时的字节数写进 `sizes`；
    2. 父进程轮询两类条件——**字节长出来了**，且 **`commit.json` 还说旧的提交点**；
    3. 两个条件都满足才 kill，并断言它**还活着**（一个自己退出的子进程与一个被杀的
       进程在盘上可能一样，而"被杀"才是这条用例要模拟的那件事）。
    """
    ...  # 完整实现见仓库 tests/test_unified_commit.py（子进程脚本走 argv，不拼 f-string）


def test_a_real_process_kill_after_the_commit_leaves_all_three_projections(tmp_path):
    """**另一个方向**：崩在提交**之后** ⇒ 该实体三个投影**全在**。

    只有前半条的话，一个"永远不提交、什么都不留"的实现会把那条用例全绿地过掉。
    """
    ...
```

- [ ] **Step 2: 实现**

```python
# 在 MultiModelStore 上：

    def put(self, key: EntityKey, *, row: dict | None = None,
            vector: list | None = None, _fail_after: str | None = None,
            _pause_before_commit: bool = False,
            _pause_after_commit: bool = False) -> int:
        """**一次提交 = 一个实体及其全部投影。**

        ## 顺序（"全在或全不在"的全部内容）

        1. **先把参数全验一遍**，一个字节都不写（列名、向量维度、钩子拼写……）
        2. 每个投影各自**追加到自己的文件**（行段、`vectors.seg` + `vectors.ids`）
        3. 全部写完 ⇒ **一次提交点**（`commit.json` 的 `.tmp` + `os.replace`）
        4. 提交之后才动**派生结构**（B+ 树索引）——索引只能指向提交过的行

        崩在 3 之前 ⇒ 那些字节**不在提交点里**（读取入口只有提交点）：进程内失败当场
        截掉（`_rollback`），进程被杀则下次打开时截掉（`_recover`）。两个时刻做的是
        同一件事，所以"半条实体"在读侧不存在。

        ## 为什么不是"写完一个投影提交一个"

        那样会留下**半条实体**：行在、向量不在。而 I-MODEL 正是为"这种事不该发生"
        而存在的——两个设计要一起看（旧路径上 `import_jsonl` 中途失败留下的 96/200
        就是这种状态，而当时**没有任何东西会报错**）。
        """
```

**实现要点**（照着写，不要自由发挥）：

- **提交点是 `commit.json`**：内容 = 每个追加式投影文件**已提交的字节长度**
  （`*.rows` / `vectors.seg` / `vectors.ids` / `nodes.map` / `*.edges`）加三张小表
  （`vector_dim` / `vector_dead` / `nodes_next`）。**先 fsync 数据、再 `os.replace`
  提交点**——反过来会留下一个指向"还没落盘的字节"的提交点，那表现成"读到半条 JSON"。
- **按字节切，不按行数**：切出来的才一定是一条完整记录（G6 那一类错法）。
- **B+ 树索引不进提交点**：它是派生结构，随时能从行段重建；绑进去只会让每次写都变成
  一次整库提交。但**每一条写路径都要进提交点**（`put_row` 也是）——少一条，那条路上
  的数据会在下次打开时被当成孤儿尾巴截掉（G114）。
- **失败的两种时刻都要有**：进程内 `_rollback()`（截回提交点 + 丢掉内存里的段对象，
  **进程内墓碑要放回去**），打开时 `_recover()`（比提交点多 ⇒ 截掉并记 `recovered_tails`；
  比提交点少 ⇒ 那是真丢数据，记 `recovered_short` 并进 `structural`）。
- **恢复之后索引文件可能是一个 0 字节的 `.btree`**（自愈填充在提交之前就会创建它，
  而 `BTreeFile` 的文件头是第一条条目写下去才落的）⇒ 0 字节 = "还没有这棵索引"（G114）。
- `_fail_after="row"` ⇒ 写完行投影后 `raise RuntimeError`（在**提交之前**），
  **报错信息里带上"这一笔已经写下去多少字节"**——"写了又回滚"与"什么都没写"在读侧
  完全一样（回滚本来就不留痕迹），夹具前提只能靠这个读数（G113 推论 1）
- `_pause_before_commit=True` ⇒ 全部写完 + fsync 之后 **`time.sleep(300)`**，让父进程 kill
- `_pause_after_commit=True` ⇒ **提交与派生结构都做完之后** `time.sleep(300)`
- 三个钩子都**当场校验形状**：拼错的钩子会静默地什么都不炸

- [ ] **Step 2b: `nodes` 映射段（spec §5.3.1）——计划原文漏了这一步**

```python
    def put_edge(self, relation, src, dst, *, _fail_after=None, ...) -> int:
        """一条边 = **一次提交**（spec §4.4）：边记录 + 两个端点的节点号。

        两者在同一次 `commit.json` 里换上去，所以**出邻接与入邻接同时可见**
        ——它们不是两份拷贝，而是同一条记录的两个方向（同一条边只存一份）。
        """
```

- `nodes.map` 一行一条 `{"node": i64, "kind": …, "src_id": …}`；节点号**从 0 递增、
  分配后跨重开永不变**（`nodes_next` 在提交点里）
- 实体级的图投影判据两头都要：**有图段而没有映射段** ⇒ `node` 进 `unverified`；
  **映射段缺了某个端点** ⇒ 那条边逐条点名，而"从图查询拿到的结果回不到身份"**当场报错**
  （静默返回空表 = G109 现象三那类"静默吞边"）

- [ ] **Step 3-5: 跑测试、变异、提交**

| 变异 | 该被哪条用例杀 |
|---|---|
| 写完每个投影就提交一次 | `test_a_failed_put_leaves_no_trace`（提交过的行留下缺口）、kill 那条 |
| 提交挪到"停顿"之后 | kill 那条（父进程轮询到"提交点已变" ⇒ 夹具前提不成立） |
| `_rollback` / `_recover` 空操作 | `test_a_failed_put_rolls_back_the_bytes_it_already_wrote` / kill 那条 |
| 提交点不记 `vector_dim` / `vector_dead` / `nodes_next` | 向量投影接没接上 / "恰好一行" / 节点号跨重开不变 |
| `in_neighbors` 直接返回 `out_neighbors`（计划原文那行"边只写 out 邻接"的等价物） | `test_an_edge_commit_makes_both_directions_visible_at_once` |
| 向量的维度校验去掉 | `test_the_vector_dimension_is_fixed_by_the_first_put` |
| `_edge_readings` 恒空（不看端点有没有节点号） | `test_the_node_mapping_is_what_makes_an_edge_reachable` |
| 0 字节的 `.btree` 当成一棵树 | `test_a_zero_byte_index_file_left_by_a_crash_is_not_a_broken_tree` |
| 派生结构（索引）挪到提交**之前**更新 | `test_a_commit_that_fails_leaves_no_trace_either`（**第三个失败时刻**：提交点自己换不过去） |
| 停顿 / `_fail_after` 落在**写盘之前** | 那两条的**夹具前提**（"从来没写过"那类假阳性，见 G113 现象一） |

```bash
git add src/sentidb/multimodel.py tests/test_unified_commit.py \
        scripts/mutation_line5_task9_unified_commit.py
git commit -m "feat(multimodel): 统一提交 —— 一次 put 落三个投影，中途 kill 全在或全不在"
```

---

## Task 10: 谓词 → 自研执行器

**Files:** `src/sentidb/relational/executor.py`（新）、`tests/test_executor.py`（新）、
`tests/test_oracle.py`（新，**原排在 Task 14**）、`src/sentidb/multimodel.py`（改：新增
`all_rows` / `kinds` / `indexed_columns`，`scan_index` 增 `high=None`）、
`src/sentidb/index/btree_file.py`（改：`range` 增 `high=None`）

> ## ⚠️ 本节下面的样例**有九处跑不起来或会静默做错事**，而且最后那句关于 `translate` 的话是假的（已实施完毕并**就地改正**，见 **G115**）
>
> 这一节是计划**动工前**写的。Step 1/Step 2 的代码块**现在已经是改正后的**（与仓库里那份
> 逐字同源，只省略与判据无关的部分），三处判据也重新写过。原稿的九处错，按严重程度排：
>
> | # | 原稿 | 真实情况 |
> |---|---|---|
> | 1 | 枚举判据用 `issubclass(c, P.Node)` | **`P.Node` 不存在**——公共基类叫 `predicate._Base`（`Node` 这个名字从来没有过）⇒ 用例在**收集期**就 `AttributeError`；而且 `inspect.getmembers(P, isclass)` 还会捞出 `datetime` 这类非节点类 |
> | 2 | `from tests.test_oracle import SqliteOracle` | `tests/` **不是包**（`test_db.py` 为同一件事写过注释）⇒ 必须写 `from test_oracle import …`；而且 `tests/test_oracle.py` 在 Task 10 时**还不存在**（计划把它排在 Task 14） |
> | 3 | `store.row_count(table)` | 真名是 `rows_in(kind)`；"全表扫"那个取数动作**当时不存在**——本次新增 `all_rows(kind)` |
> | 4 | `planner.plan_access(table, …)` 收 `answer.voteup_count` | 规划器只认 `relational/schema` 的名字：**表是 `answers`、主键列是 `answer_id`**，而取数发生在 `MultiModelStore`（单数 kind、主键叫 `src_id`）——**两份模式之间需要一座桥**，原稿一句都没写 |
> | 5 | `selectivity=_estimate(store, table, cond)` | `_estimate` **计划里没有**，而且 Task 10 时没有任何统计可接（Task 11/12 才接直方图）。改为显式参数 + 默认 `1.0`（**上界口径**），并把"这个默认值对判据不承重"论证写下来 |
> | 6 | `cond = _collect(node)` 然后 `cond[0]` 定区间 | 根是 `Or`/`Not` 时"第一支"**不是必要条件** ⇒ 按它取候选**静默少返回行**（现场：`> 250 or = 0` 里 `1000/1005/1010…` 只靠第二支成立）。改成只认**顶层合取的一支** |
> | 7 | `_bounds(cond[0])` 给两端 | `> v` / `>= v` 是**开区间**，而 `scan_index` 当时必须收一个有值的 `high`。拿魔数顶替会漏 19 位的 id（`_sort_key` 先比位数，`10**18` 挡不住 2.07e18）⇒ 本次给 `scan_index`/`btree_file.range` 加 **`high=None` = 显式无上界** |
> | 8 | `_matches` 用 `row.get(_column(node.field))` | 缺列时 `not (None == 0)` 是**真**，而 SQL 的 `NOT (NULL = 0)` 是 **unknown（行被排除）**——四行里两行答案相反，四行都**不报错**。改成缺列当场报错 |
> | 9 | "`translate.py` 改成渲染自研执行器的取数计划" | **假的**：Task 10 的 Files 与 Step 里都没有这一步，`tests/test_translate.py` 的三十多条钉着 SQL 渲染，而 spec §7.1 说的是"**加第三条后端**"（不是换掉第二条）。裁定：`translate` 一行不动，执行器**直接吃 AST** |
>
> 三条判据的改正见下面 Step 1 的注释与 Step 3 的表。

- [ ] **Step 1: 写失败测试**

> 下面是**改正后**的核心（与 `tests/test_executor.py` 逐字同源；完整正文见那个文件）。
> 与原稿的差别有三处是**判据本身**的：
>
> 1. **枚举按 `predicate._Base` 的子类**（`P.Node` 不存在），而且**覆盖面本身是一条判据**：
>    `NODE_SAMPLES` 的类型集合必须**恰好等于**语言里的节点类集合——往语言里加一种节点而
>    没加样例，用例就红（原稿只断言"不抛"，加节点时它会**静默地**继续绿）。
> 2. **"不抛就算过"不够**：一个 `execute` 恒返回 `[]` 的实现照样不抛。所以每条样例都与
>    SQLite oracle **逐行对拍**，并要求样例集合**非空**。
> 3. **`InSet` 出现两次**（`in` 与 `not in`）：`negated` 是同一个类的另一种语义，
>    只按类枚举会漏掉它。

```python
# tests/test_executor.py
"""谓词 → 自研执行器。

**第 2 条用例是本 Task 的重心**：评审第 ⑨ 条发现"`translate` 能渲染 OR、
而唯一的执行器 `execute_join` 拒绝 OR"——于是 `Or`/`Not` 两个分支**在任何公开执行路径上
都到不了**。判据不能是"OR 能跑"，要是**枚举式**的：谓词语言的**每一个**节点类型逐个构造、
逐个执行，**任何一个抛"不支持"都算失败**（返回空列表也算失败，见下面的对拍）。
"""
import inspect

import pytest

from sentidb import predicate as P
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.predicate import And, Compare, InSet, Not, Or, parse
from sentidb.relational import executor

# `tests/` 不是包（pytest 把本目录放进 sys.path），不能写 `from tests.test_oracle …`
from test_oracle import SqliteOracle


@pytest.fixture
def both(tmp_path):
    s = MultiModelStore(tmp_path / "mm"); s.create()
    for i in range(30):
        s.put_row(EntityKey("answer", 1000 + i),
                  {"src_id": 1000 + i, "body_text": f"正文 {i}",
                   "voteup_count": i * 10, "comment_count": i % 5})
    oracle = SqliteOracle.from_store(s)
    yield s, oracle
    s.close(); oracle.close()


ORACLE_CASES = [
    "answer.voteup_count > 100",
    "answer.voteup_count > 100 and answer.comment_count = 0",
    "answer.voteup_count > 250 or answer.comment_count = 0",
    "not answer.comment_count = 0",
    "answer.voteup_count in [0, 100, 200]",
    "answer.voteup_count not in [0, 100]",
    # 开区间（`>` / `>=`）、主键的范围、文本相等、空 `in []`：
    # 这四条各自钉住一处"计划里没有、但必须处理"的形状（见 G115 的第 6/7 条）
    "answer.voteup_count >= 100",
    "answer.src_id >= 1025",
    "answer.body_text = '正文 7'",
    "answer.voteup_count in []",
]


@pytest.mark.parametrize("expr", ORACLE_CASES)
def test_it_agrees_with_sqlite_row_by_row(both, expr):
    s, oracle = both
    got = sorted(r["src_id"] for r in executor.execute(s, parse(expr)))
    want = sorted(oracle.query(expr))
    assert got == want, f"{expr}：自研执行器与 SQLite 不一致"


#: 语言能构造的每一种节点各一条样例；`InSet` 两条（`negated` 也是语义）。
NODE_SAMPLES = [
    (Compare, "answer.voteup_count > 100"),
    (InSet, "answer.voteup_count in [0, 10]"),
    (InSet, "answer.voteup_count not in [0, 10]"),
    (And, "answer.voteup_count > 0 and answer.comment_count = 0"),
    (Or, "answer.voteup_count > 250 or answer.comment_count = 0"),
    (Not, "not answer.comment_count = 0"),
]


def test_every_node_type_the_language_can_build_is_executable(both):
    """**枚举式判据**：语言能构造的每一种节点，执行器都必须能执行**且答案正确**。

    现在 `Or` 与 `Not` 是抛的那个（评审第 ⑨ 条）。写成"挑几个能跑的试试"的话，
    被拒的那两个永远测不到——它们**看起来像"还没支持"**，而真正的问题是
    "渲染了却执行不了"。覆盖面那条断言是给**以后**用的（加节点而忘了加执行 ⇒ 红）。
    """
    s, oracle = both
    classes = [c for _name, c in inspect.getmembers(P, inspect.isclass)
               if issubclass(c, P._Base) and c is not P._Base]
    assert classes, "一个节点类型都没找到——枚举判据本身失效了"
    assert {cls for cls, _t in NODE_SAMPLES} == set(classes), (
        "谓词语言的节点类与样例对不上——往语言里加节点时必须同时加一条样例")
    nonempty = 0
    for cls, text in NODE_SAMPLES:
        node = parse(text)
        assert isinstance(node, cls)
        result = executor.execute(s, node)      # 不抛"不支持"、也不返回空转
        got = sorted(r["src_id"] for r in result)
        want = sorted(oracle.query(text))
        assert got == want, f"{cls.__name__}（{text}）执行结果与 SQLite 不一致"
        nonempty += bool(want)
    assert nonempty == len(NODE_SAMPLES), "有样例在 oracle 上就是空结果——它证明不了任何事"
```

- [ ] **Step 2: 实现 `executor.py`**

> 下面是**改正后**的核心函数（**与 `src/sentidb/relational/executor.py` 逐字同源**，
> 只省略与判据无关的部分；完整正文——包括模块文档那三节"取数动作与判定分开 / 规划器的结论
> 必须被执行 / 缺列不当 NULL"——见仓库里那份）。三处与原稿不同，每一处都对应一条判据：
>
> * `_pushdown_of` 只接受**顶层合取里的一支比较**（原稿的 `_collect` + `cond[0]` 在
>   `Or`/`Not` 上会**静默少返回行**）
> * `_bounds_of` 把"无上界"表达成 `high=None`（原稿隐含"两端都有值"）
> * `_value_of` 缺列**当场报错**（原稿的 `row.get` 与 SQL 的三值逻辑答案相反）

```python
# src/sentidb/relational/executor.py（节选，逐字同源）
from dataclasses import dataclass

from sentidb.predicate import And, Compare, InSet, Not, Or, _Base as _Node
from sentidb.relational import planner

#: 键集必须与 `translate._OP` 逐字相同（那份表是运算符唯一的定义）
_OPS = {"=": operator.eq, "==": operator.eq,
        "!=": operator.ne, "<>": operator.ne,
        "<": operator.lt, "<=": operator.le,
        ">": operator.gt, ">=": operator.ge}

#: `MultiModelStore` 的 kind → `relational.schema` 的表名（原稿完全没有这座桥）
RELATIONAL_TABLES = {"user": "users", "question": "questions", "answer": "answers",
                     "article": "articles", "pin": "pins"}
#: 主键在两个命名空间里的两个名字（`src_id` ↔ `answer_id`/`user_id`/…）
PK_COLUMNS = {"user": "user_id", "question": "question_id", "answer": "answer_id",
              "article": "article_id", "pin": "pin_id"}


def _bounds_of(op: str, value) -> tuple[int, int | None] | None:
    """`列 op 值` → 半开区间 `[low, high)`；`high=None` 是**无上界**。

    只有**非负整数**能变成区间：文本没有"后继"、负数在索引里不合法（`_sort_key` 拒收）、
    `!=` 是两个区间之并。这四种一律返回 `None` ⇒ 退回全表扫（答案一样、取数更多）。
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    if op in ("=", "=="):
        return (value, value + 1)
    if op == ">":
        return (value + 1, None)
    if op == ">=":
        return (value, None)
    if op == "<":
        return (0, value)
    if op == "<=":
        return (0, value + 1)
    return None


def _pushdown_of(node) -> _Pushdown | None:
    """挑一条**必要的**比较当地推条件：只认**顶层合取的一支**。

    合取里每一支对任何命中的行都必须为真 ⇒ 按它取候选不会少行。`Or`/`Not` 底下没有
    这种保证——按其中一支取候选是**静默少返回行**，所以那两种根一律全表扫。
    """
    parts = node.parts if isinstance(node, And) else (node,)
    for part in parts:
        if not isinstance(part, Compare):
            continue
        bounds = _bounds_of(part.op, part.value)
        if bounds is None:
            continue
        _table, column = _split_field(part.field)
        return _Pushdown(column, part.op, part.value, bounds[0], bounds[1])
    return None


def _value_of(row: dict, field: str):
    """**缺列当场报错**（不静默当 NULL，理由见模块文档那张四行的对照表）。"""
    _table, column = _split_field(field)
    if column not in row:
        raise ValueError(f"这一行里没有 {field} 这一列（这一行有：…）……")
    return row[column]


def _matches(row: dict, node) -> bool:
    """在一行上求值。**取数路径与这里必须分开**：索引只保证候选集**包含**全部答案。"""
    if isinstance(node, And):
        return all(_matches(row, part) for part in node.parts)
    if isinstance(node, Or):
        return any(_matches(row, part) for part in node.parts)
    if isinstance(node, Not):
        return not _matches(row, node.child)
    if isinstance(node, Compare):
        return _OPS[node.op](_value_of(row, node.field), node.value)
    if isinstance(node, InSet):
        hit = _value_of(row, node.field) in node.values
        return (not hit) if node.negated else hit
    raise ValueError(_UNKNOWN.format(name=type(node).__name__))


def execute(store, node, *, table=None, selectivity=None) -> ExecResult:
    """执行一个谓词，返回满足的行（`ExecResult`，`list` 的子类）。

    取数动作的决定：空表 ⇒ 全表扫（`plan_access` 的契约要求 `n_rows ≥ 1`）；
    没有可用区间 ⇒ 全表扫且**不问规划器**；否则问 `planner.plan_access` 并照做
    （`index` ⇒ `store.scan_index`，`scan` ⇒ `store.all_rows`）——**两个不同的存储层调用**，
    所以"规划器真的决定了取数动作"是可观测的，而不是 `--explain` 里的文字。
    """
    kind = _table_of(node, table)
    _check_ops(node)
    relational = _relational_table(kind)
    n_rows = store.rows_in(kind)                      # 原稿写的是 `store.row_count`
    before = store.row_reads
    push = _pushdown_of(node)
    if push is None:
        rows = [row for _key, row in store.all_rows(kind)]
        return ExecResult(_keep(rows, node), action="scan", choice=None, table=kind, …)
    if n_rows == 0:
        return ExecResult([], action="scan", choice=None, table=kind, …)
    choice = planner.plan_access(relational, _relational_column(kind, push.column),
                                 push.op, selectivity=(1.0 if selectivity is None
                                                       else selectivity), n_rows=n_rows)
    declared = store.indexed_columns(kind)
    if choice.kind == "index" and push.column not in declared:
        raise ValueError("两份索引声明不一致：…")     # 静默退回会让上面那句判据变成假的
    if choice.kind == "index":
        rows = [row for _key, row in
                store.scan_index(kind, push.column, push.low, push.high)]
    else:
        rows = [row for _key, row in store.all_rows(kind)]
    return ExecResult(_keep(rows, node), action=choice.kind, choice=choice, …)
```

> **实施提示**：`_matches` 里那句 `raise ValueError("还不认识")` 是**允许保留**的兜底，
> 而枚举用例保证它**走不到**（往语言里加节点时，是那条覆盖面断言先红）。
> 两件事要一起存在：兜底是为了"加了新节点类型时报错清晰"，枚举用例是为了"报错之前就红"。
> 同一个兜底在 `_children`（遍历谓词树的**唯一**一处）里也有一份，用**同一句**中文。

- [ ] **Step 3-5: 跑测试、变异、提交**

**"取数动作"这个词的口径先定下来**（不然"动作变了"没法核对）：
`index` = 调了 `store.scan_index(kind, column, low, high)`；`scan` = 调了
`store.all_rows(kind)`。两者都是存储层的方法，所以"调了哪个"与"读了几个行"
（`row_reads` 的增量，口径：一次 `_row_at` 算一次）都可观测。

| 变异 | 该被哪条用例杀 |
|---|---|
| `_matches` 不支持 `Or`（抛"不认识"） | `test_every_node_type_the_language_can_build_is_executable`（枚举）＋ OR 那条 oracle 用例 |
| `_matches` 不支持 `Not`（抛"不认识"） | 同上（枚举）＋ NOT 那条 oracle 用例 |
| `Or` 的实现写成 `all` / `And` 写成 `any` / `Not` 丢掉 | 枚举用例的**逐行对拍**（原稿那条"不抛就算过"挡不住这三条） |
| `_pushdown_of` 对 `Or` 也按第一支取区间 | `test_an_or_predicate_is_never_narrowed_by_one_of_its_branches`（**正面读数**：只靠第二支成立的 id 必须在结果里） |
| 执行器忽略 `plan_access` 的选择，永远全表扫 | `test_the_planner_choice_changes_what_the_executor_does`（**两个方向**各断一次：换掉规划器，取数动作必须跟着换） |
| 执行器永远走索引（不管规划器说什么） | 同上（`scan` 那个方向）＋ `test_a_real_input_change_moves_the_fetch_action` |
| 只用索引的候选集、不再逐行判定 | oracle 对拍里 `> 100 and comment_count = 0` 那条：候选 19 行、答案 3 行 |
| `>` / `>=` / `<=` 的边界差一 | `>= 100` / `<= 100` 那两条 oracle 用例（夹具里有 `voteup_count = 100` 那一行）；**"只加宽一点"**那种差一只改取数不改答案，由 `row_reads == 19` 那句读数杀（口径见 Step 1 与 `test_the_planner_choice_…`） |
| 缺列当 NULL（`row.get`） | `test_a_row_missing_the_column_is_reported_instead_of_treated_as_null`（同一条里拿 oracle 把"SQL 那边确实静默排除"也量出来） |
| 规划器说"有索引"而库里没有 ⇒ 静默退回全表扫 | `test_the_planner_choice_the_store_cannot_honour_is_reported` |
| 开区间（`high=None`）被当成"没有行" | `test_an_open_ended_range_means_no_upper_bound_and_both_paths_agree` ＋ `>= 100` 那条 oracle 用例 |
| 全表扫不排序（两条路的顺序对不上） | `test_the_scan_and_the_index_agree_row_by_row` |
| 空表直接喂给规划器（`n_rows = 0`） | `test_an_empty_table_is_an_empty_answer_not_a_crash` |

> **必须补的那条**（评审第 ① 条的判据）：把 `plan_access` 换成"永远返回 index"，
> 执行器发出的取数动作必须随之改变；换成"永远返回 scan"亦然。
> **不是**断言"`--explain` 的文字变了"——那是报告句。**而且**在真规划器上也要有一次
> 不换任何东西的版本：同一份数据、同一列，只换谓词（`voteup_count` vs `comment_count`，
> 规划器对前者说索引、对后者说全表扫）与只换表大小（2 行 vs 3 行，翻转点
> `crossover_rows(1.0) = 2.62`）——`test_a_real_input_change_moves_the_fetch_action`
> 与 `test_the_crossover_row_count_moves_the_fetch_action`。

> **另外两条也必须有直接用例**（"没被调用的代码要有直接用例"）：
> `test_a_predicate_without_a_range_never_touches_the_planner`（`!=` / 文本 / 浮点 /
> 负数四档：全表扫、`choice is None`、`row_reads == 30`）与
> `test_every_default_kind_maps_to_a_relational_table_with_the_same_columns`
> （那座**桥**与两份模式的对拍；差集本身在
> `test_the_two_index_declarations_differ_exactly_where_this_documents` 里逐对钉住）。

```bash
git add src/sentidb/relational/executor.py src/sentidb/multimodel.py \
        src/sentidb/index/btree_file.py tests/test_executor.py tests/test_oracle.py
git commit -m "feat(relational): 自研执行器（每一种谓词节点都执行得了，规划器的选择真的决定取数）"
```

---

## Task 11: 连接执行（真执行）

> # ⚠️ 主控自查（发动实施者**之前**做的，2026-09-30）
>
> 这一节与 Task 12/13/14 在动工前由主控逐条复核过，用 G103–G115 换来的教训去查。
> **查出 20 处缺陷**，下面每一处都给了实际做法。**这一段优先于下面的样例代码**——
> 样例里带 `...` 的地方是**不能跑的**。
>
> ## 一、顺序反了（Task 8 那个错的重演）
>
> 本节写"选择性**来自直方图**（Task 12 接上）"——**而 Task 12 排在本 Task 之后**。
> **本 Task 不许依赖直方图。** 它要证明的是"连接是自己执行的、且与 oracle 逐行相同"；
> 估计**从哪来**是 Task 12 的事。本 Task 里估计可以先是一个显式传入的数
> （`execute_join(..., selectivity_of=...)`），Task 12 再把它换成直方图。
>
> ## 二、执行器有两个（spec §1.2 的病，出现在这里）
>
> - `relational/executor.py` 的 `execute(store, node, *, table=None, selectivity=None) -> ExecResult`（Task 10 交付）
> - `relational/join.py` 的 `execute_join(store, *, base, joins, where_sql, params, select, aliases, chunk_size) -> JoinResult`（**还吃 SQL 字符串**）
>
> **裁定：`join.py` 改成消费谓词 AST，不再有 `where_sql`。**
> 每张表的取数一律走 `executor.execute`，连接本身自己做。
> **理由是 spec §1.2 那条**：留着 `where_sql` 就是"同一件事两份表示"
> （AST 一份、SQL 一份），而两份之间没有机制决定谁是权威——今天已经吃过一次
> （`translate` 能渲染 OR 而 `execute_join` 拒绝它，评审第 ⑨ 条）。
>
> 新签名（**以这个为准**）：
>
> ```python
> def execute_join(store, *, base: str, joins: list[tuple[str, str, str]],
>                  where, aliases: dict | None = None,
>                  selectivity_of=None) -> JoinResult: ...
> ```
> `where` 是 `predicate` 的 AST 节点（可为 `None`）；`selectivity_of(table, column, op, value) -> float`
> 是**可注入的估计来源**，默认给一个常数，Task 12 把它接到直方图上。
>
> **实施时这条签名留下三件事没说，都按下面裁定**（G116 现象二）：
>
> 1. **表名用哪一套 ⇒ 存储层的 kind**（`answer`/`user`/`question`，主键列写 `src_id`）。
>    硬约束：取数发生在 `MultiModelStore` 上，而 `executor.execute` 的字段名就是它认的那一套；
>    用 `relational.schema` 的复数名会立刻多出一层翻译。到规划器那一侧由
>    `executor.RELATIONAL_TABLES` / `PK_COLUMNS` 翻译（那座桥只有一处）。
> 2. **投影 ⇒ 全部列，按 `表.列` 限定**（`{"answer.src_id": …}`）。签名里删掉了线 4 的 `select`，
>    而"默认只取基表主键"那条窄路会让 Task 13 拿不到 `voteup_count` / `author_id`。
>    限定键之后 `answer.created_at` 与 `question.created_at` **不再重名**——线 4 那条
>    "`SELECT *` 会静默丢列"的理由在这个形状下不存在了。
> 3. **旧实现的去处 ⇒ `relational/sqlite_join.py`**（原样搬家）。"不再有 `where_sql`"是对
>    **`join.py`** 说的；线 4 的 CLI 与 `db.py` 的 SQLite 那一路今天还在跑（`store.py` 退役后
>    留给 oracle），把 `where_sql` 从 `join.py` 删掉而不搬走它，就是拿"两处表示"换成"编译不过"。
>
> ## 三、判据本身的问题（本线最重的一类，已 14 次）
>
> **原文那条 `assert spent <= len(rows) + 3`** 有两处硬伤：
>
> 1. **阈值没有口径。**"取数调用次数"是什么？`MultiModelStore.row_reads` 数的是 `_row_at` 一次，
>    而连接过程中**本来就要读行**——所以这个不等式在一边是"读了多少"、另一边是"返回了多少"，
>    **两个量不同源**（正是 G110 那条"逐跳 40/1143/80"的形状；**那是 2026-10-01 扩数据之前的数**）。
> 2. **它可能恒真。** 一个"外层表只读一遍、结果就是它"的实现，`spent == len(rows)`，
>    加上 `+3` 的余量，**照样过**；而它并没有"为了估而数"。
>
> **改成两次同一种操作的读数**（Task 5 的教训：`rows_after > rows_before` 之所以错，
> 就是拿了两个不同的量）：
>
> ```python
> def test_it_never_counts_rows_to_estimate(both):
>     """**判据是"两次同一种操作的增量相等"，不是"某个数小于某个数"。**
>
>     做法：同一个连接跑两遍——第一遍让 `selectivity_of` 返回估计值，
>     第二遍让 `selectivity_of` 用一个**必须先去数**的实现（记录它自己读了多少行）。
>     两者相减必须恰好是"数一遍"的开销，而**连接自身的取数不许变**。
>     """
>     s, _ = both
>     a0 = s.row_reads
>     execute_join(s, base="answer", joins=[("users", "author_id", "user_id")],
>                  where=P, selectivity_of=lambda *x: 0.1)
>     own = s.row_reads - a0                      # 连接**自己**的取数
>
>     calls = []
>     def counting(table, column, op, value):
>         calls.append(1)
>         return 0.1
>     a1 = s.row_reads
>     execute_join(s, base="answer", joins=[("users", "author_id", "user_id")],
>                  where=P, selectivity_of=counting)
>     assert s.row_reads - a1 == own, "估计路径自己读了行——它是在数，不是在估"
>     assert calls, "估计函数一次都没被调用——这条判据没量到东西"
> ```
>
> **最后那句 `assert calls` 是防"判据空转"的**：夹具若没接上估计函数，
> 前一句会在两个 0 之间成立——那就是恒真。
>
> **实施时又发现这条替代判据仍然不够**（G116 现象五）：
> 一个"**调了 `selectivity_of`、然后把返回值扔掉**"的实现照样过它（`calls` 非空、
> 两次取数也相等——因为它压根没用估计）。补的那一条是"**估计真的决定顺序**"，
> 而且要断**两个具体顺序**（不是"两者不相等"——那对一个恒返回常数的实现也是真的）：
>
> ```python
> lo = execute_join(..., selectivity_of=lambda t, *a: 0.05 if t == "answer" else 1.0)
> hi = execute_join(..., selectivity_of=lambda *a: 1.0)
> assert lo.order[0] == "answer"      # 估成 5% 的表必须打头
> assert hi.order[0] == "question"    # 全按 1.0 估时起点该是 6 行的小表
> assert ids(lo) == ids(hi)           # 换了估计不许换答案
> ```
>
> ## 四、样例跑不起来的地方（**实施后逐条改过，见 G116 现象三**）
>
> | 处 | 问题 | 实施时的裁定 |
> |---|---|---|
> | `test_it_agrees_with_sqlite_oracle_row_by_row` 的体是 `...` | **没有代码**，pytest 收集得到但什么都不测 | 写全：三表 × 四种 `selectivity_of` × 四条谓词（含 `Or`），每条先 `assert want` 防"空对空" |
> | `test_the_estimate_differs_from_the_actual_count` | 自查块说它"**只有 docstring，没有体——语法错误，pytest 直接 collection error**" | **这一条自查是错的**：① 本节样例里**根本没有这个函数**（全计划只在自查块里出现这一次）；② `def f(): """doc"""` **是合法 Python**，pytest 会**收集并通过**它——它是"一条永远绿的用例"，不是收集期报错。**这两件事的严重性恰好相反**：收集期报错看得见，"永远绿"看不见 |
> | `both` fixture | 定义在 `tests/test_executor.py` 里，本节引用它 | 本节要的**不是** `both`（那是单表 30 行 `answer` 的夹具）：三表连接要 user/question/answer 三张表，所以在新文件里自带 `world`。**"搬到 conftest"在这里是错的方向**——它会让一个只为单表对拍准备的夹具变成全局的 |
> | `tests/conftest.py`（新，放共用 fixture） | 自查块说它是"新"的 | **它已经存在**（56 行，线 3 的 `keyword_embedding` / `ivf_worthy_small_segments`）。Files 里那三个字是错的 |
> | `from tests.test_oracle import SqliteOracle` | `tests` 不是包；且跨文件 fixture 要 conftest | 对（`from test_oracle import …` 是 Task 10 的写法）——**但本节用不上它**：`SqliteOracle` 是**单表**的（`__init__(table=…)` + `_column_of(field, table)` 要求字段的表名等于这张表），三表连接它渲染不出来。本节因此自带一个 40 行的三表 oracle（建表不声明类型、`WHERE` 片段**手写**），**不复用 `test_oracle._where_sql`**——那会变成"在一个 oracle 里做被测代码要做的事" |
> | `execute_join(s, ...)` | `...` 不是合法实参，且签名已变 | 见第二节的新签名 |
> | 全部 `...` | 本节共 4 处 `...`（实测：本节的 4 处都在 Step 1 的四个用例体里） | 四处都写全了 |
>
> ## 五、还缺的判据（"该有的判据一条都没有"）
>
> 1. **连接顺序真的被用了吗**——原文只说"由 `plan_join` 决定"。要**读出来**：
>    `JoinResult` 必须带 `order` 与**每一步的取数次数**，并断言"把 `plan_join` 换成固定顺序，
>    取数次数随之改变"（与 Task 10 那条"规划器的选择真的改变取数"同形）。
>    **实施时的补充**：只断"顺序字符串变了"是恒真的（顺序变了报告当然跟着变）。要断的是
>    **表→次数**这份读数换了人（字典按表索引，单纯换顺序不会让它不相等），再加两个方向
>    （"把 12 行的 user 放到第一步之后读它变少了"／"answer 不再是第一步、要逐键探测，读它变多了"）。
> 2. **谓词下推真的发生了吗**——不推结果也对，只是慢。判据必须是
>    "第一步的取数次数 < 该表全表行数"（**而不是**"估计行数 < 全表行数"，那是文字）。
>    **实施时的补充**：这条要先**钉住估计函数**，否则"不下推"那一次会因为估计变了而**换一张表
>    打头**——"第一步"于是不是同一个东西，而那是 G7/G110 那条"两个不同源的量"的形状。
>    本 Task 的做法：`selectivity_of` 让 `answer` 估成 5%（两次的第一步都是它），
>    再把"下推 19 / 不下推 30"两个数**都**报出来，且 19 是 oracle 数出来的命中行数。
> 3. **与 oracle 逐行相同**——**这条原文只有 `...`**。要写全：三表连接 × 四种选择性，
>    `sorted(mine) == sorted(oracle)`，并断言**结果非空**（空对空是恒真，G105 的教训）。

**Files:** `src/sentidb/relational/join.py`（重写：消费 AST）、
`src/sentidb/relational/sqlite_join.py`（**新**：线 4 那版 SQLite 实现**原样搬过来**——
CLI 与 `db.py` 还在用它）、`tests/test_join_exec.py`（新）、
`src/sentidb/multimodel.py`（加 `columns_of`）、
`src/sentidb/cli.py` / `src/sentidb/db.py` / `tests/test_join.py`（各改一行 import）、
`scripts/mutation_line5_task11_join.py` + `scripts/measure_line5_task11_join.py`（新）

> **计划原文这三处是错的**（见 G116 现象三/四）：
> ① `tests/conftest.py` **已经存在**（56 行），不是"新"；
> ② `where_sql` 的调用方**不止** `join.py`——`cli.py` / `db.py` / `tests/test_join.py` 都在用，
>    只改 `join.py` 会让它们带着 `where_sql` 撞进新签名（那是"编译不过"，不是"两处表示"）；
> ③ 变异脚本这一项计划原文没有（Task 1–10 都是实交的，见 G109 推论 5）。

现在它拼 SQL 交给 SQLite；**乙里它自己执行**。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_join_exec.py
"""连接执行（真执行）。

评审第 ② 条：现在的 `execute_join` 为了"估"选择性，**先全表数两遍**
（一次 3 表连接发 7 条 SQL、12.6 ms，而等价的单条 SQLite 只要 1.1 ms）。
代价模型存在的意义就是"不执行就能估"——数出来的选择性**在结构上误差恒为 0**，
于是"模型准不准"这件事根本无法验证。

**⚠️ 本节顶部的自查块优先于这里的样例**：下面每处 `...` 都要按那一节填。

> **实施后（本样例已就地改正，见 G116）**：下面四条用例的实现在
> `tests/test_join_exec.py`（**38 条**），夹具是本节自带的 `world`（user 12 / question 6 /
> answer 30），真值是本节自带的 `_JoinOracle`（**三表**；`SqliteOracle` 是单表的，用不上）。
> 四条判据各自的**读数**在 `scripts/measure_line5_task11_join.py`。
"""


def test_it_agrees_with_sqlite_oracle_row_by_row(world, sel, sql, expr):
    """三表连接 × 四种选择性 × 四条谓词，**逐行相同**，且**结果非空**。

    "结果非空"是判据的一部分：两个空列表相等是恒真，
    而本仓库为此已经栽过三次（G105 的区间端点、G109 的 CSR、G113 的 kill）。

    真值是**手写的 SQL 片段**（`_JoinOracle.query(sql)`）——让被测的那份渲染器去生成 SQL，
    对拍就退化成"两条路一样错"。`sel` 是 `selectivity_of` 给的常数：**四种选择性不许改变答案**。
    """
    s, oracle = world
    want = oracle.query(sql)
    assert want, f"{expr} 在夹具里一条都不命中——判据当场空转"
    got = sorted(r["answer.src_id"] for r in
                 execute_join(s, base="answer", joins=JOINS, where=parse(expr),
                              selectivity_of=lambda *a: sel))
    assert got == want, f"{expr}（selectivity={sel}）：自研连接器与 SQLite 不一致"


def test_it_never_counts_rows_to_estimate(world):
    """见顶部自查块第三节——**判据是"两次同一种操作的增量相等"**。

    **再补一条"估计真的决定顺序"**（自查块那条替代判据挡不住"调了估计函数却扔掉返回值"的
    实现，见 G116 现象五）：把 `answer` 估成 5% 时它必须打头，全按 1.0 估时起点必须是
    6 行的小表——两个**具体顺序**，不是"两者不相等"。
    """
    s, _ = world
    where = parse("answer.voteup_count > 100")
    a0 = s.row_reads
    execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=lambda *a: 0.1)
    own = s.row_reads - a0
    calls = []

    def counting(table, column, op, value):
        calls.append(1)                      # "必须先去数"的那一步（真的实现会在这里读行）
        return 0.1

    a1 = s.row_reads
    execute_join(s, base="answer", joins=JOINS, where=where, selectivity_of=counting)
    assert s.row_reads - a1 == own, "估计路径自己读了行——它是在数，不是在估"
    assert calls, "估计函数一次都没被调用——这条判据没量到东西"


def test_the_join_order_changes_what_is_actually_read(world, monkeypatch):
    """见顶部自查块第五节第 1 条——**换掉 `plan_join`，取数动作随之改变**。

    断的是**表→次数**这份读数换了人（不是"顺序字符串变了"，那是恒真的），
    两个方向都断（否则"次数只是被换了个位置"看不出来）。
    """
    s, _ = world
    est = lambda t, *a: 0.05 if t == "answer" else 1.0
    greedy = execute_join(s, base="answer", joins=JOINS, where=WHERE, selectivity_of=est)
    monkeypatch.setattr(join, "plan_join", _fixed_plan(["user", "answer", "question"]))
    forced = execute_join(s, base="answer", joins=JOINS, where=WHERE, selectivity_of=est)
    assert greedy.order == ("answer", "question", "user")
    assert forced.order == ("user", "answer", "question"), "换掉的规划器没被执行"
    assert greedy.fetches != forced.fetches, "换了连接顺序，取数次数一个都没变"
    assert forced.fetches["user"] < greedy.fetches["user"]
    assert forced.fetches["answer"] > greedy.fetches["answer"]
    assert ids(greedy) == ids(forced), "换了顺序就换了答案——那是实现错了"


def test_the_predicate_is_pushed_before_the_join(world):
    """见顶部自查块第五节第 2 条——**第一步的取数次数 < 该表全表行数**。

    **估计函数先钉住**（`answer` 估成 5%），否则"不下推"那一次会换一张表打头，
    两个"第一步"就不是同一个东西（G7/G110 的形状）。19 是 oracle 数出来的命中行数。
    """
    s, oracle = world
    est = lambda t, *a: 0.05 if t == "answer" else 1.0
    want = oracle.query('a."voteup_count" > 100')
    pushed = execute_join(s, base="answer", joins=JOINS, where=WHERE, selectivity_of=est)
    plain = execute_join(s, base="answer", joins=JOINS, where=None, selectivity_of=est)
    assert pushed.fetches["answer"] == len(want) == 19 < s.rows_in("answer") == 30
    assert plain.fetches["answer"] == 30
    assert ids(pushed) == want != ids(plain)
```

- [ ] **Step 2-4: 实现、跑测试、变异、提交**

实现要点（**照顶部自查块第二节的新签名**）：

- `join.py` 消费 **AST**，不再有 `where_sql`；每张表走 `executor.execute`
  （线 4 那版 SQLite 实现**搬到 `relational/sqlite_join.py`**）
- 谓词下推：**先筛后连**（只引用一张表的合取支推到那张表的取数上）
- 连接顺序由 `plan_join` 决定，且**真的按那个顺序执行**（索引嵌套循环：逐键探测，
  每次探测都是一次 `executor.execute` ⇒ "走索引还是全表扫"仍由规划器定）
- `JoinResult` 要带 `order` 与**每一步的取数次数**（那是判据的读数面）
- **实测读数（本机）**：`1899 passed, 1 deselected`（接手时 `1860`）；
  `tests/test_join_exec.py` 38 条；`scripts/mutation_line5_task11_join.py`
  **27 条变异 + 2 条反向 canary** ⇒ 27/27 杀死、2/2 canary 存活（G116 有逐条读数）

```bash
git add src/sentidb/relational/join.py src/sentidb/relational/sqlite_join.py \
        src/sentidb/multimodel.py src/sentidb/cli.py src/sentidb/db.py \
        tests/test_join_exec.py tests/test_join.py tests/test_executor.py \
        scripts/mutation_line5_task11_join.py scripts/measure_line5_task11_join.py
git commit -m "feat(relational): 连接真执行（消费 AST、不再为了估而数一遍；与 SQLite oracle 逐行相同）"
```

---

## Task 12: 统计接上 + 规划器接上

> # 🔴 主控事后核验：本 Task 的前提是**错的**，它不是"接上"，是"建一套"
>
> （2026-09-30，核 `optimizer/stats.py` 的实际实现后写下。**这一条比下面四条都重要**，
> 因为它改变的是**这个 Task 的规模**。）
>
> ## 一、"直方图已有（16 桶）"——**那张直方图只覆盖 `timestamp`**
>
> 实测 `stats.py` 的 `Statistics` 字段是
> `n_docs / n_live / n_deleted / sources / time_edges / time_counts / analyzed_at`——
> **只有一张时间直方图**（`time_edges` / `time_counts`），**没有按列的直方图**。
>
> 而 `_range_fraction(field, op, value, stats)` 的实现是：
>
> ```python
> if field in ("timestamp", "ts"):
>     ...                                # 走时间直方图
> if field == "doc_id":
>     ...                                # 按「行号近似均匀」这个格式结论
> return 1.0                             # ← 认不出来的，一律「全部命中」
> ```
>
> **所以 `answer.voteup_count > 100` 今天估出来是 `1.0`** ——不是不准，是**没有任何信息**。
>
> ## 二、字段名还不匹配
>
> `_range_fraction` 认的是**裸名** `timestamp` / `doc_id` / `source`，
> 而关系侧的谓词字段是 **`answer.voteup_count`**（带表名，`translate._split` 的契约）。
> **这两个空间之间没有桥**——直接喂进去，它会落到最后那行 `return 1.0`。
>
> ## 三、`collect()` 读的是**线 3 的布局**
>
> `stats.collect(storage, …) -> Statistics` 扫的是 `docs.jsonl`（线 3 的向量库布局），
> 而关系侧的数据在 `MultiModelStore` 的 `<kind>.rows` 里。
> **采集器读的文件根本不是关系侧那份。**
>
> ---
>
> ## 裁定：本 Task 的范围改成"**为关系侧建一套列统计**"
>
> | 要做 | 说明 |
> |---|---|
> | **按列的直方图** | 每列一张（数值列分桶、字符串列按取值计数），**不再只有时间那一张** |
> | **字段名从 `表.列` 到统计的映射** | 一个显式的解析：`answer.voteup_count` → 查 `answer` 表的 `voteup_count` 列统计 |
> | **采集器读 `MultiModelStore`** | 新增一条按 `<kind>.rows` 扫的采集路径；**时间直方图那条路保留**（线 3 的向量侧还在用） |
> | 接进 `selectivity_of=` | Task 11 留的注入点 |
>
> **`estimate_selectivity(predicate, stats)` 这个入口是对的，可以复用**——
> 它已经把 `And`/`Or`/`Not`/`InSet`/`Compare` 都分派好了，
> **缺的只是 `_range_fraction` / `_equality_fraction` 在非时间列上有东西可查。**
>
> **判据要跟着改**：原文那三条（换直方图估计要变 / 换别的列不许变 / 估计≠实测且误差有界）
> 仍然成立，但**夹具要从"关系库的行"来**，不能再用 `docs.jsonl` 那份。
>
> **并且**：`return 1.0` 那条兜底**不许留成"静默说全部命中"**——
> 要么给出一句中文说明"这一列没有统计"，要么在估计里显式表示"未知"。
> **一个"未知"被当成"全部命中"，是代价模型里最坏的错**：它让每个候选看起来一样贵。
>
> ## ⚠️ 但**不要**去动 Task 10/11 那个 `1.0` 默认值——两者是不同的东西
>
> （2026-09-30 补。**这条不写清，实施者会照着上面那句去"修" `_every_row`，
> 把 Task 10/11 已文档化的约定和它的用例一起弄坏。**）
>
> Task 10 与 Task 11 已经建立了同一个约定，而且**写在 docstring 里**：
>
> ```python
> # relational/join.py
> def _every_row(table, column, op, value) -> float:
>     """默认估计：**上界口径**（假定全都命中），**不是**"估出来等于 1"。"""
>     return 1.0
>
> # relational/executor.py
> """选择性：`None` 是"上界口径"的 1.0（**不是**"估出来等于 1"）。"""
> ```
>
> | | 谁 | 意思 | 该不该改 |
> |---|---|---|---|
> | **"我没有估计器"** | `_every_row` / `selectivity=None` | **上界口径**：没人告诉我怎么估，那我假定全都需要——这是**安全**的一端，而且**文档化了** | **不许动**。~~Task 11 的用例钉着它（"全按 1.0 估时起点该是那张 6 行的小表"）~~ **← 这句经实测不成立，见 G117 第 5 条**：那条用例传的是 `selectivity_of=lambda *a: 1.0`（**显式注入**），钉的是注入点的语义；实测把 `_every_row` 改成 `0.333`，Task 11 那 38 条**一条都不红**。本 Task 补了一条判据（"库里有列统计时，不注入必须与显式全按 1.0 估逐字相同"）把这个默认值钉住 |
> | **"我有估计器，但这一列没统计"** | `_range_fraction` 的最后一行 | **静默说全部命中**：它**假装知道** | **这才是要改的** |
>
> **一句话**：`1.0` 作为**"没有估计器"的默认**是诚实的；`1.0` 作为**"查不到这一列"的答案**是撒谎。
> **本 Task 只碰后者。** 前者如果改了，Task 10/11 的用例会红——**那说明改错了地方**。

> # ⚠️ 主控自查（发动实施者**之前**做的）
>
> ## 一、`10**18` 这个上界**已经害过一次**，本节还在用
>
> 原文 `store.scan_index("answer", "voteup_count", 101, 10**18)`。
> **Task 10 的 G115 第 7 条实测过**：索引键是**字符串**，`_sort_key(10**18) = "1000000000000000000"`，
> 而真实的回答 id 是 19 位（`"2077887321098265863"`）——**字典序上 `"1..." < "2..."`**，
> 于是这条"取全部"的区间**静默少返回行**。
>
> **改成从数据里取上界**，不要写魔数。**魔数上界是本仓库反复出现的形状**
> （Task 3 的区间端点、Task 7 的 `10**18`、Task 10 的同一处）。
>
> ## 二、`actual == 0` 那条逃逸
>
> 原文 `assert est != actual or actual == 0`——**当 `actual == 0` 时它恒真**，
> 而一个"数出来的"实现给出 `est == actual == 0` 就过了。
>
> **改成先断言夹具前提**：`assert actual > 0, "夹具里没人满足这个谓词——判据当场空转"`。
> 这条本身也是判据：本仓库为"夹具前提没人管"栽过两次（G113 的 M43/M44 都红在夹具前提上）。
>
> ## 三、`a != b` 那条要补一个方向
>
> "换掉直方图 ⇒ 估计必须变"是**对的**（数出来的实现不随直方图变）。
> **但一个"估计恒为某个常数"的实现同样能让它成立**——只要两次换的直方图不同。
>
> **补一条反向**：换**别的列**的直方图，**这一列的估计不许变**。
> 两条一起才钉住"估计真的读了**那一列**的直方图"。
>
> ## 四、样例调的是不存在的接口
>
> `planner.estimate_rows` 与 `store.replace_histogram_for_test` **今天都不存在**。
>
> **实际做法**：Task 11 会引入 `execute_join(..., selectivity_of=…)` 这个**注入点**，
> Task 12 就是把直方图接到那个点上，**而不是发明一个 `estimate_rows`**。
> 实施时先核真实入口（本线前十个 Task 每个都在这里撞过）。

**Files:** `optimizer/stats.py`（改）、`multimodel.py`（改：一层转发）、
`relational/join.py`（改：docstring 与"接上"的写法）、`db.py`（改：那个调用点的提示）、
`tests/test_stats_to_planner.py`（新）、`scripts/mutation_line5_task12_stats.py`（新）

> **`relational/planner.py` 不在改动面里**（原文那一行是错的，见 G117 第 6 条）：
> ⚠️ 自查块第四条已经裁定"实际做法是 Task 11 留的 `selectivity_of=` 注入点，
> 而不是发明一个 `estimate_rows`"——那 planner.py 就自然一个字都不用改。
> 另外 `db.py` 那个调用点原文一处都没提（G117 第 7 条）：它的提示在改后会变成假话。

评审第 ⑤ 条：**直方图已有（16 桶），而 `relational/join.py:51` 写着"本项目没有直方图"**——同一个仓库里两侧互不相识。

- [ ] **Step 1: 写失败测试**

> ⚠️ **下面这段样例已被就地改正（G117）**：原文有三处跑不起来、一处判据挡不住错实现。
> 逐条改法与实测读数见 `## 实施中发现的问题` 的 **G117**。要点：
> ① 样例收的 `store` 夹具在 `tests/conftest.py` 里**不存在**（那里只有
> `keyword_embedding` 与 `ivf_worthy_small_segments`）；② 样例那个直方图的 `edges`
> **少一个端点**（3 个桶要 4 个端点，构造期就 `ValueError`）；
> ③ `store.replace_column_histogram_for_test(...)` 与 `store.has_column_statistic(...)`
> 不该长在 store 上（采集在 `optimizer/stats.py`，store 不持有统计快照）；`store.column_statistics()` 留着。
> ④ `assert s < 1.0 or …` 挡不住"对所有认不出的字段返回 0.5"的实现，要**同时**断"这件事被念出来了"。

```python
# tests/test_stats_to_planner.py
"""统计接上规划器（口径见下面的用例；实测读数见计划 G117）。

**⚠️ 本节顶部的 🔴 块改变了这个 Task 的范围**：现有的 16 桶直方图**只覆盖 `timestamp`**，
而 `_range_fraction` 对认不出的字段返回 `1.0`（= 全部命中）。
所以这里不是"接上"，是"**为关系侧建一套按列的统计，再把它接进估计入口**"。

**唯一复用的是那个入口**：`stats.estimate_selectivity(predicate, stats)`——
它已经把 `And`/`Or`/`Not`/`InSet`/`Compare` 全分派好了，
**缺的只是非时间列上有东西可查**。

夹具与实测读数（30 / 12 / 6 行；改前 → 改后）：
  `answer.voteup_count > 100`  1.0 → 0.6476（实测 19/30 = 0.6333，分桶那条路）
  `answer.comment_count = 0`   1.0 → 0.2（精确：5 个不同取值 ≤ 16，走取值计数）
  `answer.no_such_column > 100` 1.0 → 1/3，**且被念成"这一列没有列统计"**
"""
import pytest
from sentidb.identity import EntityKey
from sentidb.multimodel import MultiModelStore
from sentidb.optimizer import stats as opt_stats
from sentidb.predicate import parse


@pytest.fixture
def store(tmp_path):
    """样例原来收一个仓库里不存在的 `store` 夹具——夹具得自己建（G117 第 1 条）。

    三列各自落在**不同的统计形态**上：`voteup_count = i*10`（30 个不同取值 ⇒ 分桶）、
    `comment_count = i % 5`（5 个 ⇒ 精确取值计数）、`author_id`（10 个不同取值的**文本**）。
    """
    store = MultiModelStore(tmp_path / "mm")
    store.create()
    for i in range(12):
        store.put_row(EntityKey("user", f"{i + 1:032x}"),
                      {"name": f"用户{i}", "follower_count": i * 3, "answer_count": i})
    for i in range(6):
        store.put_row(EntityKey("question", 3001 + i), {"title": f"问题{i}", "created_at": i})
    for i in range(30):
        store.put_row(EntityKey("answer", 1000 + i),
                      {"author_id": f"{i % 10:032x}", "question_id": 3001 + i % 6,
                       "body_text": f"正文 {i}", "voteup_count": i * 10,
                       "comment_count": i % 5, "created_at": i})
    yield store
    store.close()


def est(stats, expr):
    """**走真实入口**：谓词 AST + **一份**列统计。

    不测 `_range` / `_equality` 这类私有名——它们是实现细节，
    钉住私有名会让"换一种实现但行为对"变成红（本仓库为这条栽过）。

    `stats` 由调用方给（不是每次现采）：换直方图那两条判据要的就是
    "同一份统计换掉某一列"，现采会把换上去的那份丢掉（G117 第 3 条）。
    """
    return opt_stats.estimate_selectivity(parse(expr), stats)


def test_an_unknown_column_is_not_silently_reported_as_all_rows(store):
    """**先钉住那条兜底。**

    `_range_fraction` 今天对认不出的字段 `return 1.0`——"未知"被当成"全部命中"。
    只断 `< 1.0` 挡不住"对所有认不出的字段返回 0.5"的实现，
    所以这里**同时**断"这一列被记为没有统计"与"理由被念出来了"（G117 第 4 条）。
    """
    stats = store.column_statistics()
    assert not stats.has_column_statistic("answer", "no_such_statistic_column")   # 夹具前提
    got = opt_stats.explain_selectivity(parse("answer.no_such_statistic_column > 100"), stats)
    assert got.fraction < 1.0, "没有统计的列被估成 1.0 —— 那是「未知」被当成了「全部命中」"
    assert [item.field for item in got.unknown] == ["answer.no_such_statistic_column"]
    assert "没有列统计" in got.note


def test_the_estimate_follows_the_column_histogram_of_that_column(store):
    """**换掉这一列的直方图 ⇒ 估计必须变。**

    数出来的实现不随直方图变——而**那恰恰是它的特征**。
    换上去的分布说"30 行里只有 5 行大于 100"（`edges` 比 `counts` 多一个端点；
    原文那组 `(0, 100, 1000) / (80, 15, 5)` 构造期就报错，见 G117 第 2 条）。
    """
    stats = store.column_statistics()
    before = est(stats, "answer.voteup_count > 100")
    swapped = opt_stats.with_column_histogram(stats, "answer", "voteup_count",
                                              edges=(0, 100, 200, 300),
                                              counts=(25, 4, 1))
    after = est(swapped, "answer.voteup_count > 100")
    assert before != after, "换了这一列的直方图估计却不变——它没读这一列"
    assert after == pytest.approx(5 / 30, abs=0.01)     # 方向也要对（`>` 不许写成 `<`）


def test_the_estimate_does_not_follow_another_columns_histogram(store):
    """**反向**：换**别的列**的直方图，这一列的估计**不许变**。

    少了这一条，一个"估计恒为某个常数"的实现照样能让上面那条通过
    （两次换的直方图不同，`!=` 就成立）。夹具前提自己带：换别列的那一次**真的换动了**。
    """
    stats = store.column_statistics()
    before = est(stats, "answer.voteup_count > 100")
    other_before = est(stats, "answer.comment_count > 3")
    swapped = opt_stats.with_column_histogram(stats, "answer", "comment_count",
                                              edges=(0, 1, 2, 3, 4, 5),
                                              counts=(1, 1, 1, 1, 25))
    assert other_before != est(swapped, "answer.comment_count > 3"), "夹具前提：换的那一列没变"
    assert before == est(swapped, "answer.voteup_count > 100"), \
        "换了**别的列**的直方图，这一列的估计跟着变了——它认错了列"


def test_the_estimate_is_not_exactly_right_and_the_error_is_bounded(store):
    """估计**不该**恰好等于实测（相等意味着它多半是数出来的），且误差有界。

    **口径**（spec §11 第 6 条）：
      `est`  = 估计命中的**比例** ∈ [0,1]（`estimate_selectivity` 的返回值）
      `actual` = 实测命中的**行数** ÷ 该表行数
    两个都是"比例"，所以能比。**上界从数据里取**，不写魔数
    （G115 第 7 条：`10**18` 在字符串键序下会静默少返回行）。

    **如实说明**：这条单独看是弱的——一个恒返回 0.5 的实现也能过
    （0.5 ≠ 0.633 且差 0.13 < 0.5）。把"恒常数"关掉的是上面那两条。
    """
    table, column, value = "answer", "voteup_count", 100
    stats = store.column_statistics()
    est_ratio = est(stats, f"{table}.{column} > {value}")

    rows = [row for _key, row in store.all_rows(table)]
    assert rows, "夹具是空的——判据当场空转"
    hi = max(row[column] for row in rows) + 1        # 上界从数据里取：这一列的最大值
    actual_rows = len(store.scan_index(table, column, value + 1, hi))
    assert actual_rows > 0, "夹具里没人满足这个谓词——这条判据会退化成恒真"
    actual_ratio = actual_rows / len(rows)

    assert est_ratio != actual_ratio, "估计恰好等于实测比例——它很可能是数出来的"
    assert abs(est_ratio - actual_ratio) < 0.5, \
        f"误差太大：估 {est_ratio:.3f} 实 {actual_ratio:.3f}"


def test_the_default_estimator_never_reads_the_column_statistics(store):
    """**边界判据**：`selectivity_of=None` 是"我没有估计器"（上界口径），不是"用库里的统计"。

    ⚠️ 块那句"Task 11 的用例钉着它"**经实测不成立**（G117 第 5 条）：那条用例传的是
    `selectivity_of=lambda *a: 1.0`（显式注入），钉的是注入点的语义。实测把
    `_every_row` 改成 `0.333`，Task 11 那 38 条**一条都不红**——所以这条判据补在这里。
    """
    from sentidb.relational.join import execute_join
    joins = [("user", "author_id", "src_id"), ("question", "question_id", "src_id")]
    stats = store.column_statistics()
    where = parse("answer.comment_count = 0")
    default = execute_join(store, base="answer", joins=joins, where=where)
    explicit = execute_join(store, base="answer", joins=joins, where=where,
                            selectivity_of=lambda *a: 1.0)
    injected = execute_join(store, base="answer", joins=joins, where=where,
                            selectivity_of=stats.selectivity_of)
    assert default.plan.reason == explicit.plan.reason
    assert {step.table: step.est_rows for step in default.plan.steps} == \
        {"question": 6, "answer": 30, "user": 12}       # 全按 1.0 ⇒ 每张表就是自己的行数
    assert injected.order[0] == "answer"                # 6/30 = 0.2 ⇒ 估 6 行，打平优先基表
```

**实现要点**（照顶部 🔴 的裁定；括号里是实交的口径，见 G117）：

| 改哪 | 改什么 |
|---|---|
| `optimizer/stats.py` 的 `Statistics` | 加 `columns: dict[tuple[str, str], ColumnHistogram]`——**按列的**分布（数值列：不同取值 ≤ 16 用**精确取值计数**、否则等宽分桶；文本列：取值计数）；`time_edges`/`time_counts` **保留**，且**允许两者都空**（= 这份统计没有库级时间维度，关系侧那份就是） |
| `optimizer/stats.py` 的采集 | 加 `collect_relational(store)`（按 `<kind>.rows` 扫，`store` 只要 `kinds/rows_in/all_rows/columns_of`）；旧的 `docs.jsonl` 那条**一个字没改** |
| `optimizer/stats.py` 的估计 | `_range` / `_equality`（原文叫 `_range_fraction`/`_equality_fraction`）**先解析 `表.列`**：拆得开就查 `stats.columns`，拆不开再走原来的裸名分支。**`return 1.0` 那条兜底改成"未知列"的顶替值 + 一句说明**（`explain_selectivity`），并且"未知"能穿过 `and`/`or`/`not`/`in` 往上传 |
| `planner` / `join` | **不改 planner**；`Statistics.selectivity_of(table, column, op, value)` **就是**注入点的签名，接上就是 `execute_join(..., selectivity_of=stats.selectivity_of)`。`_every_row` / `selectivity=None` 的 `1.0` **一个字都没动** |

**并且**：`join.py` 里那句"本项目没有直方图"**已经被 Task 11 删掉了**，本 Task 不必再删
（本 Task 改的是它上面那一节"选择性从哪来"，把"Task 12 接上"写成了可执行的写法）。


- [ ] **Step 2-4: 实现、跑测试、变异、提交**

> **实交的改动面**（原文那条 `git add` 少了三个文件、多了一个不存在的改动）：
> `optimizer/stats.py`、`multimodel.py`、`relational/join.py`、`db.py`、
> `tests/test_stats_to_planner.py`、`scripts/mutation_line5_task12_stats.py`。
> **没有** `relational/planner.py`（见上面的 Files 说明）。

```bash
git add src/sentidb/optimizer/stats.py src/sentidb/multimodel.py src/sentidb/db.py \
        src/sentidb/relational/join.py tests/test_stats_to_planner.py \
        scripts/mutation_line5_task12_stats.py
git commit -m "feat(optimizer): 关系侧按列统计接进连接估计（未知列不再冒充「全部命中」）"
```

---

## Task 13: 多模型查询 —— showcase

> # ⚠️ 主控自查（发动实施者**之前**做的）
>
> ## 一、四处 `...` 是**实参**，不是省略号
>
> `mq.hybrid(..., order="graph_first", k=10)` —— 这个 `...` 在函数调用里是 `Ellipsis` 对象，
> **语法合法、语义荒谬**，跑到运行期才炸（而且报错不会指向"你忘了填参数"）。
> `mq.explain(...)` 同理。**四处都要写成真实参**（`text=` / `follower=` / `k=`）。
>
> ## 二、`out_neighbors` 返回的是 `EntityKey`，不是裸 id
>
> 原文 `assert row["author_id"] in mq.out_neighbors(SEED)`——**拿一个字符串去比 `EntityKey` 列表**。
>
> **Task 9 的 G113 现象四已经裁定过**：`out_neighbors` **入参两种都收、返回 `EntityKey`**
> （spec §5.3.1："跨模型说话一律用 `EntityKey`"）。**这条断言按原文写永远是 `False`。**
> 改成 `EntityKey("user", row_author_id) in mq.out_neighbors(SEED)`，
> 并且 `SEED` 本身要用 `EntityKey`。
>
> ## 三、`sorted(a) == sorted(b) == sorted(c)` 对一个**忽略 `order` 的实现恒真**
>
> 这是 Task 8 那个错的形状（"三样东西一致"可以是因为它们**走的是同一条路**）。
> 一个把 `order=` 参数丢掉的实现，三次调用返回**完全相同**的东西，断言照样绿。
>
> **要补的是"三种顺序真的做了不同的工作"**：
> `hybrid()` 必须返回**每一步的取数读数**（图遍历碰了几个节点、关系取了几行、向量打了几分），
> 断言三种顺序的**读数两两不同**，而**结果相同**。
> **两条一起**才说明"选了不同的路、走到同一个地方"。
>
> ## 四、"改代价常数会改选择"要防止**空转**
>
> 原文只断 `!= first`。若 `mq.explain(...)` 因为 `...` 而恒抛异常，或用例根本没接上代价模块，
> 这条会以**非预期异常**收场（看起来像红，其实什么都没测）。
> 要**同时断言两个具体值**（改之前是什么、改之后是什么），而不是只断"不相等"。

**Files:** `src/sentidb/multimodel.py`（改：`hybrid` / `explain` / `relational_part` /
`HybridPlan` / `HybridResult` / 可选的 `embedding=`）、
`src/sentidb/optimizer/cost.py`（改：`hybrid_score_costs` 收拢代价算术）、
`src/sentidb/db.py`（改：`hybrid_costs` 改成转发，**公开名与既有用例一个都不动**）、
`tests/test_multimodel_query.py`（新）、
`scripts/mutation_line5_task13_hybrid.py`（新）、`scripts/measure_line5_task13_hybrid.py`（新）。
**不是** `src/sentidb/db.py` 上做这条查询——见下面的 🔴。

> ## 🔴 落点改了这一条（主控事后核验时发现，比上面四条都重要）
>
> 计划原文写的是"`src/sentidb/db.py`（改）"。**那是错的落点。**
>
> **实测**：线 4 的
>
> ```python
> SentiDB.hybrid_query(text, *, where, base, joins, order, vector, content_ids, …)
> ```
>
> **还在**，而它要**调用方每次传 `content_ids=`**——就是那个"两库之间的桥"。
>
> 而 `MultiModelStore` 今天**已经拥有全部三个投影**：
> `get_vector` / `vector_rows` / `vector_live_rows` / `_has_vector`，
> **而且只有一个提交点**（`commit.json`，Task 9）。
>
> **在 `SentiDB` 上做这条查询，等于把 §4.3/§4.5 刚消掉的"两库桥"又请回来。**
>
> **裁定：`hybrid` 落在 `MultiModelStore` 上。**
> `SentiDB.hybrid_query` 是线 4 的旧路径（两个库、调用方传桥），
> 按 §4.5 的同一条逻辑**移出被测路径**（留作旧路径/对照，不再接新查询）。
>
> **这正是 spec §1.2 那条病在这个计划里的第 3 次出现**：
> 同一个能力有两份机制（旧的 `SentiDB.hybrid_query`、新的 `MultiModelStore`），
> 而计划原文挑的是旧的。
>
> **判据要能区分这两者**：新的 `hybrid` **不许接受 `content_ids=` 参数**
> （它是桥，而新库里不需要桥）——**没有这个参数，就写不出"两库"版本**。

```
"我关注的人写的、赞同>100 的回答里，和这句话最像的 10 条"
   = 图（follows 遍历） + 关系（voteup_count 范围） + 向量（相似度）
```

- [ ] **Step 1: 写失败测试**

> ### ⚠️ 下面这一块已按 **G118** 就地改正（原样照抄**跑不到 PASS**，5 处）
>
> 实测过的 5 处，逐条对照（细节与读数在 G118）：
>
> 1. **`v["work"]` 打在返回值上**：`hybrid` 返回的是一个 `list`，`v["work"]` 是
>    `TypeError`。落点是 `HybridResult`（`list` 子类，带 `.work`）——与
>    `join.JoinResult` / `executor.ExecResult` 同一条纪律。
> 2. **`text=` 要一个嵌入模型，而 `MultiModelStore` 原本没有**：裁定为**可选的
>    `embedding=`**（与 `SentiDB(data_dir, embedding=…)` 同一个做法），
>    判据夹具走 `vector=`（确定性），另有一条专门测 `text=`。
> 3. **`explain(text=Q, follower=…, k=10)` 少了 `vector=`**：只给向量的调用解释不了自己。
>    `explain` 与 `hybrid` 收**同一套参数**。
> 4. **`Q` / `SEED_USER` / `mq` / `oracle` 一个都没定义**：夹具要自己写（与 Task 12 的
>    G117 现象一同一个形状）。
> 5. **`test_the_same_query_without_the_relational_condition…` 只证明了"关注"那一维**：
>    它把 `min_voteup` 留在默认 100，所以"范围"那一维没被这一条碰到——已补
>    `relational_part` 的两个口径（`follower=None` = 89 条 vs 没有关注对象 = 0 条）。

```python
# tests/test_multimodel_query.py
"""多模型查询。**本方案的验收中心。**

这条查询**用旧模型表达不出来**——没有 `follows` 表就没有"我关注的人"。
而在乙里它不是"两个库加一段胶水"，是**一次真正的多模型计划**：
规划器要在图遍历、索引扫描、向量检索三种路径之间选顺序。
"""
import pytest


def test_end_to_end_returns_k_rows_all_satisfying_the_relational_condition(mq):
    """端到端：返回 10 条，**每条都满足关系条件**。

    "每条都满足"这句要真的逐条查——只断言"返回了 10 条"的话，
    一个不筛的实现照样过（它返回的是全库最像的 10 条）。
    """
    got = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=100, k=10)
    assert len(got) == 10
    followees = set(mq.out_neighbors(SEED_USER))          # ← 是 EntityKey 的集合
    for row in got:
        assert row["voteup_count"] > 100, f"{row['src_id']} 不满足赞同>100"
        # **Task 9 的 G113 现象四**：`out_neighbors` 返回 `EntityKey`。
        # 计划原文拿字符串去比，那条断言**永远是 False**。
        assert EntityKey("user", row["author_id"]) in followees, \
            f"{row['src_id']} 的作者不是我关注的人"


def test_the_fixture_would_expose_an_unfiltered_top_k(mq, oracle):
    """**夹具前提**：不加关系条件的那批 id 里真的有违反条件的行（G118 第 6 条）。

    没有这一条，上面那条"逐条满足"可以对着一个"全库最像的本来就是我关注的人"的
    夹具变绿——那时它量的是夹具，不是被测代码。
    """
    assert oracle.top_k(QUERY, None, 100, 10) != oracle.top_k(QUERY, SEED_USER, 100, 10)


def test_the_same_query_without_the_relational_condition_gives_a_different_set(mq):
    """**这条是"关系条件真的生效了"的判据**（防"它其实没筛"）。

    同一个向量查询、同样的 k，不加关注条件时必须给出**不同**的一批 id。
    两条一起才说明"筛"这件事发生了——只测"每条都满足"的话，
    一个把关系条件实现成"恒真"的实现也能过（它返回全库最像的 10 条，
    而那 10 条**碰巧**都是我关注的人的概率极低，但不是零，
    所以夹具要大到让"碰巧"不成立）。
    """
    a = {r["src_id"] for r in mq.hybrid(vector=QUERY, follower=SEED_USER, k=10)}
    b = {r["src_id"] for r in mq.hybrid(vector=QUERY, follower=None, k=10)}
    assert a != b, "加了关系条件结果一模一样——它多半没筛"


def test_the_whole_query_agrees_with_the_oracle_row_by_row(mq, oracle):
    """**整条查询**与三表 oracle 逐条相同（判据 1 的加强版）。

    SQLite 判关系条件，名次由本文件手写的余弦判——被测代码一行都不复用。
    一个筛对了但**名次算反**的实现能过上一条，过不了这一条。
    """
    got = mq.hybrid(vector=QUERY, follower=SEED_USER, min_voteup=100, k=10)
    want = oracle.top_k(QUERY, SEED_USER, 100, 10)
    assert want, "oracle 也是空的——空对空是恒真"
    assert [row["src_id"] for row in got] == want


def test_the_relational_part_agrees_with_sqlite_oracle(mq, oracle):
    """关系部分（图 + 范围）与 **SQLite oracle** 逐条相同。

    **必须自带三表 oracle**：`tests/test_oracle.py` 里的 `SqliteOracle` 是**单表**的
    （`_column_of` 要求字段表名等于那张表），渲染不出"关注 ⋈ 回答"。
    Task 11 已经为连接自带了一份三表 oracle，这里同样处理。
    """
    mine = sorted(mq.relational_part(follower=SEED_USER, min_voteup=100))
    assert mine == sorted(oracle.followee_answers(SEED_USER, 100))
    assert mine, "两边都是空的——空对空是恒真（G105 的教训）"


def test_the_three_orders_agree_on_the_result_but_not_on_the_work(mq):
    """三种顺序**结果相同、读数不同**。

    **两个断言缺一不可**：
    - 只断"结果相同"⇒ 一个**忽略 `order` 参数**的实现照样过
      （三次调用走同一条路，结果当然相同）——这正是 Task 8 那个错的形状。
    - 只断"读数不同"⇒ 一个**乱走但答案错**的实现能过。

    读数口径：每一步的取数次数（图遍历碰了几个节点、关系取了几行、向量打了几分）。

    **但"两两不同"本身还是不够**（G118 第 7 条）：往 `work` 里塞一个"顺序名"字段的实现
    也能让三个元组不同。所以下面还有一条**逐个断具体值**的。
    """
    runs = {o: mq.hybrid(vector=QUERY, follower=SEED_USER, k=10, order=o)
            for o in ("graph_first", "relational_first", "vector_first")}
    got = {o: sorted(r["src_id"] for r in v) for o, v in runs.items()}
    assert got["graph_first"] == got["relational_first"] == got["vector_first"], \
        f"三种顺序结果不一致：{got}"
    assert len(got["graph_first"]) == 10, "结果不是 10 条——'相同'可以是因为三边都空"

    work = {o: tuple(sorted(v.work.items())) for o, v in runs.items()}
    assert len(set(work.values())) == 3, \
        f"三种顺序的取数读数没有两两不同——`order` 很可能被忽略了：{work}"


#: 每一路四个读数的**具体值**（都是推出来的：图节点 = 起点 + 两个关注对象；
#: 关系取数按路不同；`planning_rows` = 选路那一次枚举）。夹具口径见测试模块的 docstring。
EXPECTED_WORK = {
    "graph_first": {"graph_nodes": 3, "relational_rows": 12,
                    "vector_scored": 12, "planning_rows": 89},
    "relational_first": {"graph_nodes": 3, "relational_rows": 89,
                         "vector_scored": 12, "planning_rows": 0},
    "vector_first": {"graph_nodes": 3, "relational_rows": 29,
                     "vector_scored": 106, "planning_rows": 89},
}


@pytest.mark.parametrize("order", sorted(EXPECTED_WORK))
def test_the_three_orders_do_the_exact_designed_work(mq, order):
    """**每一路四个读数逐个断具体值**——这是"选了不同的路"唯一挡得住伪造的形式。"""
    result = mq.hybrid(vector=QUERY, follower=SEED_USER, k=10, order=order)
    assert result.work == EXPECTED_WORK[order]


def test_the_pinned_order_does_no_extra_reading_than_auto(mq):
    """**钉死 order 与 auto 选中同一条路，总取数必须相同**（多算一遍才是缺陷）：

    选路要数出 `m`，而 `relational_first` 要的候选集**就是**同一次枚举读出来的——
    必须复用，不是再读一遍。
    """
    auto = mq.hybrid(vector=QUERY, follower=SEED_USER, k=10)
    pinned = mq.hybrid(vector=QUERY, follower=SEED_USER, k=10, order="relational_first")
    assert auto.order == "relational_first"
    assert auto.work == pinned.work


def test_changing_a_cost_constant_changes_the_chosen_order(mq, monkeypatch):
    """**改代价常数会改变选择**——这是"规划器真的在算"的判据。

    **断两个具体值，不是只断"不相等"**：只断 `!=` 的话，
    一个"永远抛异常"的 `explain` 也会以非预期异常收场，
    看起来像红、其实什么都没测（本线为这类空转栽过多次）。
    """
    from sentidb.optimizer import cost
    lo = cost.PRE_MS_PER_VEC
    before = mq.explain(vector=QUERY, follower=SEED_USER, k=10)
    assert before.order == "relational_first", f"改之前应当是关系先，实测 {before.order}"
    assert before.m_rows == 12 and before.n_live == 106
    monkeypatch.setattr(cost, "PRE_MS_PER_VEC", lo * 100)
    after = mq.explain(vector=QUERY, follower=SEED_USER, k=10)
    assert after.order == "vector_first", f"把 pre 内核价乘 100 之后应当翻到向量先，实测 {after.order}"
    assert before.order != after.order
```

- [ ] **Step 2: 实现要点（`MultiModelStore` 上，不是 `SentiDB`——见顶部 🔴）**

> **已按 G118 就地改正**（原文两处）：返回值那句话说错了（`work` 长在**结果对象**上，
> 不是"每一行"），而 `explain` 的签名少了 `order=` / `vector=`。

```python
def hybrid(self, text=None, *, follower, min_voteup=100, k=10,
           order="auto", vector=None) -> HybridResult:
    """图 + 关系 + 向量**一次计划**。

    **没有 `content_ids=` 参数，这是判据的一部分**（见顶部 🔴）：
    它是线 4"两个库"时代的桥，而这里三个投影同属一个库、同一个提交点。

    返回 `HybridResult`（`list` 的子类：每一行 = 回答的列 + `score`），
    另带 `.work`（四个取数读数）、`.plan`、`.order`、`.candidates`。
    **读数长在结果对象上，不是长在每一行上**——它是"这一次查询"的属性。
    """

def explain(self, text=None, *, follower, min_voteup=100, k=10,
            order="auto", vector=None) -> HybridPlan:
    """返回 `order` / 两种代价 / 候选数 `m` / 翻转点 `m*`。

    与 `hybrid` 收**同一套参数**：钉死某条路时要能解释它，只给向量的调用也要能解释。
    """
```

三种顺序：

| 顺序 | 怎么走 | 读数上的特征（口径见 `HybridResult.work`） |
|---|---|---|
| `graph_first` | 遍历 `follows` 拿作者集合 → **按作者**取他们的回答 → 按 `voteup_count` 筛 → 向量打分 | `relational_rows` 只有关注对象写的那些 |
| `relational_first` | 走 `voteup_count` 索引拿候选 → 用关注集合筛作者 → 向量打分 | `relational_rows` = 赞同数达标的全部回答 |
| `vector_first` | 给**全库**向量打分 → 按名次往下走，边走边核关系条件 | `vector_scored` = **真的打了几条分**（Task 19 的裁定 ② 之后：**零向量跳过**）——Task 13 当时的库里没有零向量，所以它**碰巧**等于 `n_live`；**那之后不要把它当 `n_live` 读**（生产库上实测 `3697 = 3720 − 23`） |

`order="auto"`：算两种代价，关系先更便宜就关系先，否则向量先
（spec §7.3，翻转点 `m* = 0.162 · n_live`）。**`auto` 不选 `graph_first`**：
模型的两个代价项说的都是"先取候选"的两条路，而图先与关系先在**打分那一笔**上同价，
打平按既有纪律取更确定的那条——它不是不许用，是要**显式要**。


- [ ] **Step 2-4: 实现、跑测试（含真数据）、变异、提交**

**真数据验收**（`data/relational.db`，种子 `c329b6c2…`，`scripts/measure_line5_task13_hybrid.py`）：

| 量 | 读数 | 口径 |
|---|---|---|
| 种子 | **`c329b6c208d187555c62c232a40ecf15`**（曹多鱼） | 候选最多的那个（与线 4 同一条规则），**恰好就是计划里那个种子** |
| 关系侧候选 `m` | **214** | 关注 + `voteup_count > 100` 的回答数；与裸 SQL 逐条相同 |
| 向量侧 `n_live` | **1433** | 活着的向量行（= 有正文的回答数，与线 4 同口径） |
| 翻转点 `m*` | **231.8**（报出时写作 232） | `BRUTE/PRE × n_live` |
| 两种代价 | 关系先 1.455 ms / 向量先 1.576 ms | ⇒ `relational_first` |
| 三条顺序 | 结果三边相同（各 10 条）；读数两两不同 | 见下表 |
| 关系部分 | 自研 **214** 条 vs 裸 SQL **214** 条，**逐条相同** | 真值在 `data/relational.db` 上，另外一个连接 |

**三条顺序的真库读数**（口径：一次 `_row_at` 算一次取数）：

| order | `graph_nodes` | `relational_rows` | `vector_scored` | `planning_rows` |
|---|---|---|---|---|
| `graph_first` | 41 | 1128 | 214 | 243 |
| `relational_first` | 41 | 243 | 214 | 0 |
| `vector_first` | 41 | 80 | 1433 | 243 |

`graph_nodes = 41` = 起点 + 出度 40；`relational_first` 那 243 行是"赞同数达标的全部回答"
（`m = 214` 是其中作者也被关注的那些），而**图先在真数据上比关系先读得多**
（1128 = 40 个关注对象写的全部回答）——那只说明"图先不一定更便宜"，
模型里的两个代价项本来也只覆盖另外两条路。

> **原文那一格经实测只需改措辞，不改数**：原文写"自研实现要复现同一组数"，
> 而实测**逐字复现了**（214 / 232 / 1433）——因为"候选最多的种子"恰好就是
> 计划里那个 `c329b6c2…`。**这不是"比照旧数验收"**：`m` 是自研关系侧数出来的、
> 与裸 SQL 逐条相同，`m*` 是从 `cost.py` 的两个常数算出来的（G118 现象八）。

```bash
git add src/sentidb/multimodel.py src/sentidb/optimizer/cost.py src/sentidb/db.py \
        tests/test_multimodel_query.py \
        scripts/mutation_line5_task13_hybrid.py scripts/measure_line5_task13_hybrid.py
git commit -m "feat(multimodel): 多模型查询 —— 图+关系+向量一次计划（本方案的验收中心）"
```

---

## Task 14: 迁移 + SQLite oracle + 报告 + 验收

> # 🔴 主控事后核验：**"本应改动很小"是错的**，而且它就是计划自己要求报告的那个发现
>
> （2026-09-30，核 `loader.py` 实际实现后写下。）
>
> 计划原文：
>
> > `loader.py` 已经是"raw → store"的独立一层，**本应改动很小**。
> > **若改动很大，那本身是一个发现（说明那一层的抽象不够干净），要如实报告。**
>
> **实测：改动很大。**
>
> | 量 | 读数 |
> |---|---|
> | `loader.py` 总行数 | 336 |
> | `store.execute` / `executemany` | **12 处** |
> | 含 `INSERT` / `SELECT` / `PRAGMA` 的字符串 | **27 处** |
> | `MultiModelStore` 有没有 `foreign_key_check` 的等价物 | **没有**（对应物是 `verify()` / I-MODEL） |
>
> **所以它不是"raw → store"的一层，是 "raw → SQLite" 的一层。** 它的一多半代码在做
> SQL 的事：建表、`INSERT OR REPLACE`、`PRAGMA foreign_key_check`。
>
> ## 裁定：把 `loader.py` 拆成两半，只换其中一半
>
> | 一半 | 处置 |
> |---|---|
> | **提取**：`html_to_text` / `pin_to_text` / `pick_body` / 从 `data/crawl/` 读出实体 | **留着，一行不用改**——这是它真正的价值（那三条提取规则是真数据实测出来的，见 G4/G5/G6） |
> | **写入**：12 处 SQL + `foreign_key_violations`（PRAGMA）+ 建表 | **换掉**——改用 `MultiModelStore.put(key, row=…, vector=…)` / `put_edge(…)` |
>
> **`foreign_key_violations` 的替代物是 `verify()`，但语义不同**，必须说清：
>
> | | 外键（旧） | I-MODEL（新） |
> |---|---|---|
> | 查什么 | 子行的父行**在不在** | 一个实体的**各个投影在不在且一致** |
> | 粒度 | 逐条边 | 逐条实体 × 逐个投影 |
> | 谁保证 | SQLite 的 `PRAGMA` | 提交点 + `verify()` |
>
> **I-MODEL 严格更强**（它同时覆盖"行在不在"和"向量在不在"），
> 但**它的读数形式不同**（`gaps` 而不是一组行）。
> **旧 `foreign_key_violations` 那几条用例不能直接搬**——要按 `verify()` 的形状重写，
> 并**保留原来的语义断言**："悬空边会被报出来"（G2 那条）。
>
> ## 迁移的判据（原文一条都没有，这里补齐）
>
> | 判据 | 为什么 |
> |---|---|
> | 迁移后**七张表的行数**与 `data/relational.db` **逐表相同** | 最低限度。**但不够**（G6：行数一个不差而 14 条正文被静默截断） |
> | 抽一条实体，**它的投影都在**（`verify(key).ok` 且 `fully_verified`） | 这才是"迁移"而不是"倒数据" |
> | 迁移后与 **SQLite oracle 逐行相同**（同一批谓词） | 独立真值 |
> | **oracle 不许调用被测代码**（只读行段，不走 `scan_index`） | Task 10 的提醒：oracle 一旦调用被测代码，对拍就退化成"两条路一样错" |
> | **`put` 的调用次数 == 实体数** | §4.5 那条强约束的可观测形式：区分"读旧库 → 一次 `put()` 进新库"与"把新库挂到旧段表上" |
>
> **最后一条尤其要留**：它是本 Task 唯一能区分**两种迁移做法**的判据，
> 而 §4.5 明确禁了第二种。

> # ⚠️ 主控自查（发动实施者**之前**做的）
>
> ## 一、`tests/test_oracle.py` **已经存在**了——Task 10 建的
>
> Task 10 为了做"与 oracle 逐行对拍"提前把它落了（并在 G115 里说明"Task 14 直接用"）。
> 实测现状：`class SqliteOracle` 带 `__init__(table="answer")` / `load(rows, columns)` /
> `from_store(store, kind="answer")` / `query(node)` / `close()`，**外加 5 条自测用例**。
>
> **所以本节的 Step 1 不是"新写 `SqliteOracle`"，是"接着用它"。**
> 计划原文写的 `files` 里那个"（新）"是错的。
>
> ## 二、本节样例里那条自测用例**永远不会跑**
>
> ```python
> class SqliteOracle:
>     ...
>     def test_the_oracle_itself_is_right_on_a_hand_computed_case():   # ← 在 class 里
> ```
>
> 它是**类的一个方法**，不是模块级函数——**pytest 收集不到它**。
> 而它正是"一个算错的 oracle 会让所有对拍变成两条路一样错"的唯一防线。
> **Task 10 已经把这条挪到模块级并写成了 5 条**（见上面的实测现状）。
>
> ## 三、样例调的是不存在的签名
>
> 原文 `o.load([(1, 10), (2, 200), (3, 150)], ("src_id", "voteup_count"))` 与
> `o.query("answer.voteup_count > 100")`——**第二个是 SQL 字符串，而真实签名收 `node`（AST）**。
> 又一处"两种表示"（与 Task 11 的 `where_sql` 同一个形状）。
>
> ## 四、本节**一条迁移的判据都没有**
>
> "`loader.py` 的输出目标换成 `MultiModelStore`"——**只有动作，没有读数**。
> 本仓库的规矩是判据写成行为句，所以至少要四条：
>
> | 判据 | 为什么要 |
> |---|---|
> | 迁移后的**七张表行数**与 `data/relational.db` 逐表相同 | 行数是最低限度，但**不够**（G6：行数一样而正文被截断过） |
> | 抽一条实体，**它的三个投影都在**（`verify(key).ok` 且 `fully_verified`） | 这才是"迁移"而不是"倒数据" |
> | 迁移后**与 SQLite oracle 逐行相同**（同一批谓词） | 独立真值 |
> | **`MultiModelStore` 不许调用被测代码**——oracle 只读行段，不走 `scan_index` | Task 10 的提醒：oracle 一旦调用被测代码，对拍就退化成"两条路一样错" |
>
> **并且**：迁移是 §4.5 那条强约束的现场——"**读旧库 → 一次 `put()` 进新库**"，
> **不是**"把新库挂到旧的段表上"。判据要能区分这两种：前者每一步都过 `MultiModelStore.put`，
> 后者会绕开它。**"绕开"是可观测的**：`put` 的调用次数必须等于实体数。

**Files:** `src/sentidb/relational/loader.py`（改）、`tests/test_oracle.py`（**已存在，改**）、`reports/course_report.md`、`README.md`

- [ ] **Step 1: 接着用 `tests/test_oracle.py`（**不是新写**——它已经存在）**

> ## ⚠️ 下面这段原文样例**不要照抄**，三处都是错的
>
> ```python
> class SqliteOracle:
>     ...
>     def test_the_oracle_itself_is_right_on_a_hand_computed_case():   # ← ① 在 class 里
>         o = SqliteOracle(); o.load([(1,10),(2,200),(3,150)], ("src_id","voteup_count"))
>         assert sorted(o.query("answer.voteup_count > 100")) == [2, 3]  # ← ② SQL 字符串
> ```
>
> | # | 错在哪 |
> |---|---|
> | ① | 方法写在 **class 里** ⇒ **pytest 收集不到** ⇒ **永远不会跑**。而它正是"oracle 自己也要被测"的唯一防线 |
> | ② | `o.query(...)` 收的是**谓词 AST**，不是 SQL 字符串。喂字符串进去会**静默走不到**（或抛在很深的地方） |
> | ③ | 原文的 `from_store` 体是 `...`；`__init__` 也和真实签名不同 |
>
> **真实现状**（`tests/test_oracle.py`，**202 行，Task 10 交付**，已实测）：
>
> ```python
> class SqliteOracle:
>     def __init__(self, table: str = "answer") -> None: ...
>     def load(self, rows, columns) -> "SqliteOracle": ...
>     @classmethod
>     def from_store(cls, store, kind: str = "answer") -> "SqliteOracle": ...
>     def query(self, node) -> list: ...          # ← node 是 AST
>     def close(self) -> None: ...
> ```
>
> **它的 5 条自测用例已经在模块级**（Task 10 改对了）：手工算的、空 `in` 列表、
> 跨表谓词要拒、没数据要拒、`load` 是替换而不是累加。
>
> **本 Step 要做的是**：
>
> 1. **读一遍那 5 条**，确认它们真的在测 oracle 而不是被测代码
> 2. **确认它是单表的**（实测：`_column_of` 要求字段表名等于 `self.table`）
>    ⇒ **多表查询要自带 oracle**（Task 11 已经为连接自带了一份三表 oracle，照它做）
> 3. 迁移验收要用的真值查询，**逐条确认 oracle 支持**（不支持的当场说，别绕过去）


- [ ] **Step 2: `loader.py` 的输出目标换成 `MultiModelStore`**

它已经是"raw → store"的独立一层，**本应改动很小**。若改动很大，那本身是一个发现
（说明那一层的抽象不够干净），要如实报告。

> ### ⚠️ 已按 **G119** 就地改正（上面这段的裁定**成立**，但"怎么换"与判据口径都要改）
>
> **实测：改动很大**，而且"改动很大"扩展出来的问题比这句话预想的多。三条原文没说的：
>
> | # | 原文没说的 | 实测 |
> |---|---|---|
> | ① | SQL 那一半**不能删** | `tests/test_relational_loader.py` 有 5 条钉着 SQL 路径的读数（`PRAGMA foreign_key_check` 的四元组、半开 `sqlite3` 连接塞孤儿、裸 `SELECT`），而 `verify()` 的读数是 `gaps`、形状不同 ⇒ **搬不过去**。裁定：**新增**多模型那一半，SQL 那一半原样留着并标明"另一条写入路径" |
> | ② | `put` 对 `VECTORIZABLE` 的 kind **缺向量即报错**，而真数据里没有向量列 | 迁移必须自带 `embedding=`（`HashingEmbedding(128)`）；`user` **不能**给向量（它不该有向量投影）。原文一个字没写 |
> | ③ | 列要**与七张表逐列对应**，不能用 `multimodel.DEFAULT_SCHEMA` | 那是示例小表（`user` 只有五列）⇒ 列少了"逐行相同"这条判据就没得比（G6 那一类正是这样漏掉的） |
>
> **判据口径也要改**（G119 第 3、4 条）：`rows_in()` **不是行数**（含墓碑：第一遍装载恰好相等、
> 第二遍翻倍），要用 `len(all_rows(kind))`；`follows` 用 `edge_count("follow")`、
> `contents` 用派生的 `contents_rows()`——**七张表里有两张不是一个"表"**。

- [ ] **Step 3: 报告与 README**

- 报告新增一节：架构、I-MODEL、多模型查询的实测
- README 的命令**逐条实跑、原样贴输出**（这个项目曾因"推出来的声明"公开作废过一句）

```bash
git add src/sentidb/relational/loader.py tests/test_oracle.py reports/course_report.md README.md
git commit -m "feat: 迁移到多模型存储 + SQLite 真值源 + 报告与 README（命令全部实跑）"
```

---

## Task 15: 门面 —— 让 `MultiModelStore` 有一个生产调用方

> **spec 裁定承接**：§7.3.1（**「跑通」必须包括「从命令行敲得出来」**——showcase 的验收口径
> 包含两条，缺一条都不算跑通）。

> ### 这个 Task 不在原计划里，它是**计划的结构性缺失**，不是实现漏了
>
> Task 14 交付完的当天实测（三条命令，都不是推断）：
>
> ```
> git grep -n "MultiModelStore" -- src/sentidb/cli.py src/sentidb/web.py   # 0 行
> git grep -n "MultiModelStore" -- src/sentidb/db.py                      # 1 行，在 docstring 里（L211）
> git grep -n "\.hybrid(" -- src/                                         # 0 行
> ```
>
> 也就是说：线 5 的 showcase **只有测试调用方**。`MultiModelStore` 是一个岛——
> 而"建了没有调用方"正是 spec §1.2 给这个项目定的那一条病，线 5 存在的全部理由就是治它。
>
> 原因不在任何一步的实现上，在**计划的形状**上：线 4 的计划的最后一个 Task 是
> "CLI / Web 接上"（`cli.py` 里那三条子命令就是那个 Task 的产物），线 5 的 14 个 Task
> 里**一个都没有**。所以这条不是"再补一个功能"，是把 showcase 从"测试里跑得通"
> 变成"用户敲得出来"——`## 完成标准` 里"多模型查询在真数据上端到端跑通"那一条，
> 缺的正是这一步。
>
> **先读 Task 14 的 G119 现象二**：SQL 那一半**不能删**（旧用例钉着它的读数）。
> 本 Task 是"接一条新路"，**不是**"拆旧路"——旧路原样留着，只在 help 里指个方向。

> ### ⚠️ 已按 G120 就地改正
>
> **Step 2 的 handler 骨架原文有四处在实施时被实测推翻**（逐条读数见 G120 现象一）：
> `_make_embedding` 真名是 `_embedding`；`MM_HYBRID_ORDERS` **不存在**（真名
> `multimodel.HYBRID_ORDERS`，且**必须写成限定名**——`cli.py:112` 已经有一个同名的
> 线 4 常量，裸名字导入会**静默覆盖**它，实测全量 `1 failed, 1990 passed`，那 1 条是
> 本 Task 新加的、**既有 1983 条一条都没红**）；`--explain` **也必须给模型**
> （`MultiModelStore.explain` 第一步就 `_query_vector`）；`row['answer_id']` 与
> `row.get('title')` **不存在**（主键列是 `PK_COLUMN = "src_id"`，回答表没有 `title` 列）。
>
> 另外**注册一条子命令要同步五处**（注册表 / `main()` 的"可用：…"提示 / 模块 docstring
> 的"N 个子命令" / epilog / `tests/test_cli.py:2465` 那个手写期望集合），原文**一个字没提**
> ⇒ G120 现象二。Step 3 那条 `git grep` 命令也写错了（要 `content_ids` 下划线，不是
> `content-ids`）⇒ G120 现象四。下面各处已就地改正。

- [ ] **Step 1: 库要记住"是谁建的"（`schema.json` 记 embedding 名）**

  现状（实测，不是推断）：`schema.json` 只有 `columns` / `indexed` 两段（`_load` L702–709），
  维度在 `commit.json` 的 `vector_dim` 里（L2753）。**模型名一个字都没记**。

  后果：拿 128 维的 hash 库去 `hybrid(text=…)`，只要维度撞上就**静默给出噪声名次**，
  全程不报错。线 4 已经为这件事付过代价，`cli.py:67` 写着它的裁定：

  > 打开已有库时 `--embedding` 传了就必须与盘上一致：拿 512 维的 hash 去查 bge 建的库，
  > 余弦名次全是噪声，这种错必须在**开库时**报出来

  **判据 7（不发明新纪律）**：照抄这一条，只是在多模型库上实现它。

  ```python
  # multimodel.py — create() 增一个关键字参数，写进 schema.json
  def create(self, schema=None, indexes=None, *,
             embedding_name: str | None = None) -> None:
      ...
      payload = {"columns": {...}, "indexed": {...}}
      #: 记下**建库的那个模型**。`None` = 建库时没说是谁（老库 / 只放向量不放文本的库）。
      self.embedding_recorded: str | None = (
          None if embedding_name is None else str(embedding_name))
      if self.embedding_recorded is not None:
          payload["embedding"] = {"name": self.embedding_recorded}
      ...
  ```

  ```python
  # multimodel.py — _load() 顺手把模型名记下来（**它已经解析过这份 payload 了**，
  # 不要在 __init__ 里再 read_text 一遍：同一份文件两处解析，改动时必然只改一处）
  def _load(self, meta: Path) -> None:
      payload = json.loads(meta.read_text(encoding="utf-8"))
      ...
      self._columns = {k: tuple(v) for k, v in payload["columns"].items()}
      self._indexed = {k: tuple(v) for k, v in payload.get("indexed", {}).items()}
      section = payload.get("embedding")
      self.embedding_recorded: str | None = (
          section.get("name") if isinstance(section, dict) else None)

  # multimodel.py — __init__：**位置很讲究**
  #   `self.embedding = embedding` 在 L604，而 `meta` 到 L639 才有；
  #   把校验写在 L604 旁边会 NameError（`meta` 还没定义）。
  #   所以：L637 那几行属性初始化里加 `self.embedding_recorded = None`，
  #   校验放在 `if meta.is_file(): self._load(meta)` **之后**，`self._committed = ...` 之前。
  self.embedding_recorded = None          # 库没说是谁建的 ⇒ None（老库是常态，不是错）
  meta = self.path / "schema.json"
  if meta.is_file():
      self._load(meta)
  if (embedding is not None and self.embedding_recorded is not None
          and type(embedding).__name__ != self.embedding_recorded):
      raise ValueError(
          f"库是用 {self.embedding_recorded} 建的，这次给的是 "
          f"{type(embedding).__name__}——两个模型的向量不在同一个空间里，"
          f"分数会全变而**不报错**。要用这个模型请另建一个库"
          f"（spec §1.2：一个库一份身份）")
  self._committed = self._load_commit()
  ```

  > **这条校验挡不住"维度不同"** —— 那件事**已经有人管**：`_check_vector_dim`
  > 在写第一条向量与 `verify()` 里都会拿库里的 `vector_dim` 对。本 Step **不重复**
  > 那一条，只补"同维度、不同模型"这唯一的漏网情形（hash 与一个维度恰好相同的
  > 别的模型：维度全对、名次全噪声）。

  **三条口径必须先写清再写用例**（判据 6：数字/结论要连口径一起读）：

  | 情形 | 行为 | 理由 |
  |---|---|---|
  | 库有记录 + 传了 embedding + 名字不同 | **开库当场 `ValueError`** | 线的向量空间被换掉，是"名次全错而不报错" |
  | 库有记录 + 传了 embedding + 名字相同 | 正常开 | —— |
  | 库有记录 + **没传** embedding | 正常开 | `vector=` 那条路不需要模型，替调用方加载权重是另一件事 |
  | 库**没有**记录（Task 14 迁出来的真库、`embedding_name=None` 建的库） | 正常开，`embedding_recorded is None` | **老库是常态，不是错**；但门面要把它**打出来**（Step 2），不静默 |

  最后一行是这个 Step 最容易写错的地方：把"没记录"当成错会当场打红 Task 14 迁出来的真库；
  把它当没事则回到"静默给噪声名次"。裁定：**开库不报错，报出来**。

  用例（`tests/test_mm_facade.py`）：
  * `test_a_store_built_by_another_model_refuses_to_open`：建两个库，一个
    `embedding_name="HashingEmbedding"`、一个 `"BgeEmbedding"`（**不用真加载 bge**：
    传一个 `embed` 可调用的假对象、类名不同即可），拿其中一个的 embedding 去开另一个
    ⇒ `pytest.raises(ValueError, match="不在同一个空间")`。
  * `test_a_store_without_a_recorded_model_still_opens`：`embedding_name=None` 建的库 +
    传 embedding ⇒ **不抛**，且 `store.embedding_recorded is None`（这一条钉的是"老库不是错"）。
  * `test_create_records_the_model_name`：建库后**重新打开**（模拟另一个进程）⇒
    `embedding_recorded == "HashingEmbedding"`（不断 `create` 的返回值——那对一个
    "只改了内存属性"的实现恒真）。

- [ ] **Step 2: 一条 CLI 子命令 `mm-hybrid`，**它没有 `--content-ids`**

  这是本 Task 的判据中心。把线 4 的 `hybrid` 与本条**逐条**摆在一起看：

  | | 线 4 `hybrid` | 线 5 `mm-hybrid` |
  |---|---|---|
  | 库 | `--data-dir`（向量）+ `--db`（SQLite）**两个** | `--store`（`MultiModelStore`）**一个** |
  | 桥 | `--content-ids` **required**（`content_id ↔ doc_id` 映射文件） | **没有这个参数** |
  | 关系条件 | `--where` + `--base` + `--join` + `--select`（SQL 片段 + 表名） | `--follower` + `--min-voteup`（两个值） |
  | 执行器 | `sqlite_join.execute_join` | `relational.join.execute_join`（AST） |
  | 提交点 | 两个库各一个 | `commit.json` 一个 |
  | 计划 | `explain_hybrid` | `store.explain()` |

  删除 `--content-ids` **不是省事，是本方案的全部主张**（spec §4.5）：
  三个投影同属一个库、同一个提交点，所以没有桥要有人维护。
  证据必须是**可核对的**，不是"我说没有就没有"：
  下面第一条用例断言的是 `--content-ids` 这个词**不在** `--help` 的文本里。

  ```python
  # cli.py — 与 p_hybrid 并列，**不复用**它的参数（复用了就会继承那条桥）
  p_mm = sub.add_parser(
      "mm-hybrid",
      help="多模型查询（线 5）：一个库、一个提交点，没有 content-id 桥；"
           "「我关注的人写的、赞同>100 的回答里，和这句话最像的 10 条」")
  p_mm.add_argument("--store", required=True,
                    help="多模型库目录（Task 14 迁出来的库；一个库装三种模型）")
  p_mm.add_argument("--follower", required=True, help="关注者 id（图那一侧的起点）")
  p_mm.add_argument("--min-voteup", type=int, default=100, help="赞同数下界（默认 100）")
  p_mm.add_argument("--query", required=True, help="查询文本")
  p_mm.add_argument("-k", type=int, default=10, help="返回条数（默认 10）")
  p_mm.add_argument("--order", choices=list(MM_HYBRID_ORDERS), default="auto",
                    help="执行顺序；auto = 按两种代价算（默认）")
  p_mm.add_argument("--embedding", choices=["hash", "bge"], default="hash",
                    help="查询文本的编码模型；必须与建库时的一致（不一致在开库时报错）")
  p_mm.add_argument("--verify", action="store_true",
                    help="先跑一遍 I-MODEL 校验（`store.verify()`），把结论打出来")
  p_mm.add_argument("--explain", action="store_true",
                    help="只算计划：报出两种代价、候选数 m、翻转点 m* 与选路理由")
  p_mm.set_defaults(handler=_cmd_mm_hybrid)
  ```

  `MM_HYBRID_ORDERS` 从 `multimodel` **导入**、不在这里重抄一遍
  （`_check_hybrid_order` 是那条规则唯一的一份权威；这里抄一份就有了第二份，
  而两份不一致的表现是"CLI 说支持、库里当场报错"）。
  **⚠️ 已按 G120 就地改正如下（原文那个名字不存在，而且"导入"这件事有撞名的坑）**：
  真名是 `multimodel.HYBRID_ORDERS`；**写成限定名** `choices=list(multimodel.HYBRID_ORDERS)`
  （`from sentidb import multimodel`），**不要** `from sentidb.multimodel import HYBRID_ORDERS`
  ——`cli.py:112` 已经从 `sentidb.db` 导入了**同名不同值**的线 4 那一个，裸名字导入会把它
  静默覆盖、把 `hybrid --order` 的可选值换掉，而**既有 1983 条一条都不会红**（实测，
  见 G120 现象一之二）。**也不要**在 cli.py 里另定义一个 `MM_HYBRID_ORDERS`——那正是
  上面警告的"第二份权威"。并补一条判据：`p_mm` 的 `--order` 可选值 ==
  `multimodel.HYBRID_ORDERS`、`p_hybrid` 的 == `db.HYBRID_ORDERS`、**且两者不相等**。

  handler 的骨架（**四种顺序的字符串逐字来自 `multimodel`**，不写死在这里）：

  ```python
  def _cmd_mm_hybrid(args) -> int:
      from sentidb.multimodel import MultiModelStore
      # ⚠️ 已按 G120 就地改正：原文是 `None if args.explain else _make_embedding(...)`，
      #    两处都错——`_make_embedding` 这个函数不存在（真名 `_embedding(kind)`），
      #    而 `--explain` **也不能**省掉模型：`MultiModelStore.explain` 第一步就是
      #    `self._query_vector(text, vector)`，它要校验一遍查询向量。原文那个写法让
      #    `--explain --query "这句话"` 必然报"传了 text= 而这次打开库时没有给 embedding="
      #    （Step 4 的 README 第 2 条命令正是这一条）。
      embedding = _embedding(args.embedding)
      store = MultiModelStore(args.store, embedding=embedding)
      if args.verify:
          report = store.verify()
          print(report)
          if not report.ok:
              return 1
      # 库有没有记下建它的模型：**打出来**，不静默（Step 1 的第四条口径）
      print(f"# 库记录: embedding={store.embedding_recorded or '未记录（老库）'}")
      if args.explain:
          plan = store.explain(args.query, follower=args.follower,
                              min_voteup=args.min_voteup, k=args.k, order=args.order)
          for line in _mm_plan_lines(plan):
              print(line)
          return 0
      result = store.hybrid(args.query, follower=args.follower,
                           min_voteup=args.min_voteup, k=args.k, order=args.order)
      for line in _mm_plan_lines(result.plan):
          print(line)
      # ⚠️ 已按 G120 就地改正：原文是 `row['answer_id']` + `row.get('title','')`——
      #    行段的主键列是 `PK_COLUMN = "src_id"`（`answer_id` 不存在，KeyError），
      #    而回答表**没有 `title` 列**（`title` 只在 question/article 上）。
      for row in result:
          print(f"{row['score']:.4f}\t{row['src_id']}\t{row.get('body_text', '')}")
      if result.exhausted:
          print(f"# 只给出 {result.returned} 条（要了 {result.k} 条）——"
                f"库里符合关系条件的就这么多", file=sys.stderr)
      return 0
  ```

  四个**必须钉住**的地方（每一条都对应一种"看着对、其实没接上"的实现）：

  1. **`--content-ids` 不在 help 里。** `test_mm_hybrid_has_no_bridge`：
     `assert "--content-ids" not in p_mm.format_help()`——并且**同时**断言线 4 的
     `p_hybrid` 里**有**它（否则一个"把两条子命令都删掉"的实现也能过）。
     **⚠️ 已按 G120 就地改正**：断 `format_help()` 的**文本**是选错了口径——help 里
     **正当地**写着"线 4 要两个库加一座 `--content-ids` 桥，这里没有"，那句话里的这个词
     出现在**散文**里，于是这个写法会把"把桥的事写进说明书"的实现判红。
     正确的口径是"**它不是这条路上的一个选项**"，断两样：
     `"--content-ids" not in {a.option_strings for a in p_mm._actions}`，**并且**把桥的
     参数敲上去 argparse 当场拒收（`main([...]) == 2`）。
  2. **与直接调 API 逐行相同。** `test_the_cli_and_the_api_agree_row_by_row`：
     同一个 store、同一条查询，`capsys` 抓 CLI 输出、另一路直接调
     `store.hybrid(...)`，按 `answer_id` **有序**比对——顺序也要相同
     （顺序不同说明 CLI 又排了一次，那是第二份实现）。
     夹具照抄 `tests/test_multimodel_query.py`（线 5 的 showcase 用例都在这个文件里，
     **实测的文件名**）里那套小库的建法，**不要另建一套**——两套夹具的差别会变成
     "CLI 路对、API 路错"这种谁都看不懂的红。
  3. **`--explain` 与真跑的那次是同一份计划。** `test_explain_prints_the_same_plan_as_the_run`：
     断言 CLI 打出的 `m` / `m*` / 两个代价与 `store.explain(...)` 的**逐字**相同
     （`_mm_plan_lines` 唯一实现，explain 与 run 共用它——两处各写一遍必然漂移）。
  4. **模型不一致在开库时报错、而不是给出噪声。** `test_mm_hybrid_refuses_the_wrong_model`：
     建库写 `embedding_name="HashingEmbedding"`，CLI `--embedding bge`（用假对象打桩
     `_make_embedding`）⇒ 退出码非 0、stderr 里有"不在同一个空间"。

  > ### ⚠️ 这一步的坑：`--embedding bge` 会真加载权重
  >
  > `_make_embedding("bge")` 会 `import sentence-transformers` 并加载数百 MB 权重
  > （`cli.py:172` 写着这件事）。**用例里一律打桩**（monkeypatch `_make_embedding`），
  > 不要在一个 CLI 用例里真加载 bge——那会让这个文件在没装权重的机器上红，
  > 而那个红与"门面接没接上"无关。

  > ### ⚠️ 已按 G120 就地改正
  >
  > 上面那段里**函数名是错的**：`cli.py` 里**没有 `_make_embedding`**，真名是
  > `_embedding(kind)`（`cli.py:194`）。`cli.py:172` 那个**行号是对的**——它在
  > `_embedding_class` 的 docstring 里，那句话（bge 要 `import sentence-transformers`
  > 与数百 MB 权重）逐字成立。**结论对、证据里的名字是假的**。
  > 所以打桩要打的是 `_embedding`。
  >
  > 另一条实测的补丁：本 Task 的夹具沿用 `test_multimodel_query.py` 那套小库，而它的
  > 向量是 **2 维**的；真 `hash` 是 `HASH_DIM = 512` ⇒ CLI 直接跑会报"查询向量有 512 维，
  > 而这个库的向量空间是 2 维"。用例里把 `_embedding` 打桩成 `HashingEmbedding(dim=2)`
  > （**类名不变**，于是 Step 1 那条模型校验照样参与）。

- [ ] **Step 3: 旧路退役 —— 只改"牌子"，不改行为（spec §4.5）**

  §4.5 的原文是"`MultiModelStore` 是唯一的库，`commit.json` 是唯一的提交点，
  `SegmentDirectory` 降级成迁移工具"。**执行时的裁定要比它保守**，理由是 G119 现象二
  已经测出来的事实：旧路径的用例钉着 SQL 那一半的读数，删了就是删既有用例。

  所以这一步只做**三件事，全是文字与指向**：

  1. `db.py:211` 那条 docstring（"真正的实现是 `optimizer.cost.hybrid_score_costs`"）
     **保留**——它是对的，而且是"算术只有一处"的证据。
  2. `db.SentiDB.hybrid_query` / `explain_hybrid` 的 docstring 各加一段：
     **"这条路径不再接新查询（spec §4.5）：新查询走 `MultiModelStore.hybrid`，
     它没有 content-id 桥。这里留着是因为它的用例钉着 SQL 那一半的读数。"**
  3. CLI `hybrid` 子命令的 `help` 末尾加 `（线 4；新查询见 mm-hybrid）`。

  **一条代码都不删**，因为这一步的判据就是"旧用例一条不改仍全绿"：

  * `test_the_old_hybrid_command_still_works_and_still_needs_the_bridge`：
    旧 `hybrid --help` 里**仍有** `--content-ids`（退役不是拆掉），
    且 `git grep` 出来的 SQL 路径调用方数量**没有减少**
    （用 `tests/test_cli.py` + `tests/test_hybrid.py` 里既有的那批调用方用例兜底，
    一条不放宽——**这两个文件名是实测的**，不是"应该有这么个文件"：
    `git grep -l "content_ids" -- tests/` 给出的是 `test_cli.py` / `test_hybrid.py` /
    `test_multimodel_query.py`）。

  > ### ⚠️ 已按 G121 就地改正（上面那一条判据的**前半句**点了一个不存在的东西）
  >
  > **用例名 `test_the_old_hybrid_command_still_works_and_still_needs_the_bridge`
  > 全仓库不存在**（实测 `git grep -n "test_the_old_hybrid_command_still_works" -- tests/`
  > **0 行**）。括号里那两个文件名反而**是实测的**——所以这条是"结论对、证据里的名字是假的"，
  > 与 G120 现象四同一个形状（**本 Task 第三次**）。真正的兜底就是那两个文件里既有的
  > 调用方用例，判据写成："`python -m pytest tests/test_cli.py tests/test_hybrid.py -q`
  > 全绿"（本轮实测 **160 passed**，连同 `tests/test_mm_facade.py`）。
  >
  > 另外两处**核过、属实**，一并记在这里免得下一个人再核一遍：
  > * `db.SentiDB.hybrid_query` / `db.SentiDB.explain_hybrid` **真是这两个名字**
  >   （`db.py:1519` / `db.py:1494`），所以第 2 步那两段 docstring 加在它们身上；
  > * 那条 `git grep`（按 G120 现象四改正成下划线 `content_ids` 之后）**真的**给出
  >   原文写的那三个文件。**未改正**的 `git grep -l "content-ids" -- tests/` 现在给 **2** 个
  >   文件（`test_cli.py` + Step 2 新增的 `test_mm_facade.py`）——依旧产不出那份清单。
  > * 旧路**一行没删**的读数（改前 = 改后）：`content_ids` 在 `tests/test_cli.py` 3 处 /
  >   `tests/test_hybrid.py` 4 处；`hybrid_query|explain_hybrid` 在 `src/cli.py` 11 /
  >   `src/db.py` 9 / `src/multimodel.py` 3 / `src/optimizer/cost.py` 1；`hybrid --help`
  >   里**仍有** `--content-ids`（连 usage 行都在）。

- [ ] **Step 4: README 实跑 + 报告 + G 条目**

  **一个必须先解决的前提（实测）**：`data/` 下**没有任何 `schema.json`**——
  Task 14 那次 431.6 s 的真库迁移写进了临时目录，跑完就没了。所以
  "多模型查询在真数据上端到端跑通"目前是**测过、但不能按需复现**的读数。

  README 要贴的命令必须是**便宜的、可复现的**，裁定：README 走一个小库，
  真库那次读数留在报告里（它已经有口径与秒数）：

  ```bash
  python scripts/make_mm_demo.py data/mm_demo        # 建一个小多模型库（秒级）
  python -m sentidb.cli mm-hybrid --store data/mm_demo --follower u1 \
      --min-voteup 100 --query "这句话" -k 3 --explain
  python -m sentidb.cli mm-hybrid --store data/mm_demo --follower u1 \
      --min-voteup 100 --query "这句话" -k 3 --verify
  ```

  三条命令**逐条实跑、原样贴输出**（这个项目曾因"推出来的声明"公开作废过一句）。
  报告新增一小节"§11 门面：showcase 从测试里走到命令行"，把上面那张
  线 4 / 线 5 对照表与 `--content-ids` 消失的证据写进去。

  > ### ⚠️ 已按 G121 就地改正（这一段有**一个错断言**与**两个没说的前提**）
  >
  > **1. "`--explain` 那条命令也必须给 `--embedding`"——不成立**（这是派单时反复强调的
  > 那一句，实测推翻了它）：上面第 2 条命令**原样**跑出**退出码 0**，完整计划打得出来。
  > 原因是 `--embedding` **有默认值** `hash`（`cli.py` 的
  > `add_argument("--embedding", …, default="hash")`），而 Step 2 的骨架已按 G120 现象一
  > 改成**无条件** `embedding = _embedding(args.embedding)`。"`--explain` 也要模型"这件事
  > **是真的**（`MultiModelStore.explain` 第一步 `_query_vector(text, vector)`），但它
  > 在命令上由**默认值**满足。真正跑不起来的是 Step 2 骨架的**原文**那一版
  > （`None if args.explain else …`）——那一版已改正。
  > 所以 README 里**不给**这条命令加 `--embedding`（加了反而与"原样实跑"冲突），
  > 改为在 README 里写明这件事。
  >
  > **2. "秒级"有一个没说出口的前提：库里向量的维度必须与 CLI 的 `--embedding hash` 一致。**
  > `cli.py` 的 `HASH_DIM = 512`（原文引的是 `cli.py:175`；**Task 18 之后实测在 `cli.py:179`**，见 G122），而 `load_all_multimodel` 自己的默认是
  > `HashingEmbedding(128)`——照后者建，CLI 一打开就报"查询向量有 512 维，而这个库的
  > 向量空间是 128 维"。demo 因此**从 `cli.HASH_DIM` 取维度**（不另写一个 512）。
  > 实测建库 **0.68–0.80 秒**（冷启动第一次 1.67 秒），"秒级"这句**成立**。
  >
  > **3. 真库那一条路：README 里必须写两条命令，而且第二条现在跑不通——照实写。**
  > * `python scripts/migrate_line5_task14.py --keep build/mm_real` ⇒ 实测 **381.3 秒**、
  >   四条判据全过（原文只写了"真库那次读数留在报告里"，没写这条路**已经能两条命令敲出来**）。
  > * `mm-hybrid --store build/mm_real/mm --follower c329b6c208d187555c62c232a40ecf15 …`
  >   ⇒ **退出码 1**："查询向量有 512 维，而这个库的向量空间是 128 维"。根因与修法见
  >   **G121 现象四**（hash 的维度被两处各定了一次；模型名那道闸对维度不同是**瞎的**）。
  >   本轮**没有**替它做选择（会移动 Task 13/14 的口径）。
  > * `--keep` 的路径**不能落在 `data/` 下**：`scripts/migrate_line5_task14.py:108-109`
  >   有护栏"工作目录不许落在 data/ 里"，实测 `--keep data/mm_real` 退出码 1。用 `build/`
  >   （`.gitignore:6`）。

  报告也不必声称真库端到端可复现——**如实写"测过、需 7 分钟重跑、没有留盘"**。
  **⚠️ 已按 G121 就地改正下面这段的改动面与提交方式**（原文那条 `git add` 列错了文件：
  它把 Step 1 的 `multimodel.py` 留在里面，却**漏了 Step 3 的 `db.py` / `cli.py`** 与
  建库记模型名那一处的 `loader.py`；而 `git commit -m` 在 **PowerShell** 里带引号/多行
  **会失败**，本仓库的规矩是 `git commit -F <临时文件>`）：

  ```bash
  # 本 Task 分三次提交（每个 Step 一次），改动面分别是：
  #   ① 建库记模型名 + 生产路径判据：
  #      src/sentidb/relational/loader.py  scripts/migrate_line5_task14.py  tests/test_mm_facade.py
  #   ② Step 3 只加牌子（一行代码都不删）：src/sentidb/db.py  src/sentidb/cli.py
  #   ③ Step 4 README 实跑 + 报告：scripts/make_mm_demo.py  README.md  reports/course_report.md
  # 本条（G121 + Task 17 正文 + Task 18）另一次。
  ```

---

## Task 17: spec §4.6 的落地 —— 批提交与缓存失效时机

> **编号是写入顺序，不是执行顺序**：本 Task 必须在 **Task 16（核验 + 合并）之前**执行。
>
> ### 这个 Task 的由来：**同形状的偏离，第三次**
>
> 线 4 承诺过 `btree_file.py` 而计划末尾没列它（L657）；线 5 在改动面表 L117 承诺
> `cli.py` 是"多模型查询入口"而 14 个 Task 里没有它。**这一次更隐蔽**：
> **spec §4.6 是一份写全了的裁定**（§4.6.1 批提交、§4.6.2 缓存失效时机，连"预期"都写了
> `O(E×N) → O(N+E)`），实测读数也有（431.6 秒 / 7410 实体 / 4115 边，见 G119 现象六）——
> **但它既没有 Task 号，也没有进 `## 完成标准`。**
>
> 于是 Task 16 Step 1 那张映射表**看不见它**（那张表只核完成标准里的条目），
> Task 16 Step 3 的调用方审计**也看不见它**（审计只查"已经存在的东西有没有人用"）。
> **两条新检查都漏掉的那一格，是"spec 里的裁定没有任何任务承接"。**
> 所以本轮再补一条检查（Task 16 Step 6）与本 Task。

- [ ] **Step 1: 先把"现在有多慢"变成一条**不靠计时**的判据**

  **不要用耗时做判据**：CI 上计时不稳定，而且"快了一点"对一个仍然是 `O(E×N)` 的实现
  也可能成立——那是典型的"错误实现也能满足的断言"。

  要断的是**读了几次映射表**：`_node_map()` 每次真的读盘建表时给一个计数器加一
  （口径：**一次真的读盘 + 建正反两张表算一次**；命中缓存不算）。
  然后：

  * 连续 `put_edge` **E** 条边、其间**不提交** ⇒ `node_map_reads` **不随 E 增长**（≤ 一个常数）；
  * 对现在的实现，这个数是 **E**（每条边各读一遍）——**先把这个读数记下来**，
    它是"改之前"的现场，也是这条判据能区分对错的证明。

  **必核**：`_node_map()` 的实际名字与位置、以及 `self._nodes = None` 那两处
  （spec §4.6.2 写的是 L1388 / L1542）。**spec 里引用的行号也未经实测**——
  先 `git grep -n "_nodes = None" -- src/sentidb/multimodel.py` 核一遍再动手，
  对不上就以实测为准并记进 G 条目。

  > **已核**（G121 现象六，实测）：`self._nodes = None` 在 **L1425 / L1579**，
  > `self._vector_ids = None` 在 **L1423 / L1578**，`_append_bytes` 在 **L1410**，
  > `_committed_vector_ids` 在 **L1624-1644**（**Task 18 的插入把它整体下移 17 行 ⇒ 实测 L1641-1661**，见 G122）。spec 原先引的 L1388 / L1542 **是错的**。

  > ### ✅ 这一步的测量装置**已经入库了**，别重写：`scripts/measure_line5_task17_node_map.py`
  >
  > 它**已经**做了这条 Step 要的两件事（两个方法都在进程里包一层数，跑完在 `finally` 里还原，
  > **不改源码**），并且**已记下"改之前"的基线读数**（2026-10-01 实测，本机）：
  >
  > ```
  >    边数 N | 节点表 reads | 节点表 lines | 向量清单 reads
  >       25 |           50 |        1,225 |            0
  >       50 |          100 |        4,950 |            0
  >      100 |          200 |       19,900 |            0
  >      200 |          400 |       79,800 |            0
  >  实体 20 |            0 |            0 |           20
  >  实体 50 |            0 |            0 |           50
  > ```
  >
  > * **`节点表 reads = 2N`，一条不差**（两个端点各一次整表重读）；
  > * **`节点表 lines ≈ 2N²`**：N 每翻一倍这一列涨 **4.01 倍**（4.04 / 4.02 / 4.01）——
  >   **平方项被直接量出来了**；
  > * **`向量清单 reads = N`**（`_append_vector` 在追加之前要读 `vector_live_rows()`）。
  >
  > **改之后该看到**：`节点表 reads` 塌成**小常数**、`lines` 掉到 **≈ 2N**；
  > 向量那一列**同样塌下来**（spec §4.6.2 的裁定：两个缓存都改，但**增量表对读侧的可见性不同**）。
  >
  > ### ⚠️ 但这只在**【表二】那一路**成立（Task 17 实测改正，2026-10-01）
  >
  > **上面这句话我写漏了一个前提**：它描述的是**"同一份工作装在一个批里"**那一路。
  > **现成脚本的默认那一路是【表一】（逐条提交）**，而它改之后**不塌**：
  >
  > | | 改之前 | 改之后 |
  > |---|---|---|
  > | 【表一】逐条提交：reads | 2N（25/50/100/200 边 ⇒ 50/100/200/400） | **N**（25/50/100/200） |
  > | 【表一】逐条提交：lines | ≈2N²（1,225/4,950/19,900/79,800） | **≈N²/2**（600/2,450/9,900/39,800） |
  > | 【表二】整批一次：reads | ——（那时没有批接口） | **2 / 2 / 2 / 2** |
  > | 【表二】整批一次：lines | —— | **恰好 2N**（50/100/200/400） |
  >
  > **⇒ 逐条那一路只是"常数减半、斜率没变"** —— 而这**不是没改好**：
  > **每条边各自一次提交，就必然每条边重读一次"已提交状态"** ⇒
  > **判据 1 的那句"其间不提交"，只有批能表达** ✓。
  >
  > **所以读这张表要先看是哪一张**（脚本现在打两张表，各自的标题里写着口径）。
  > **一个"加个 LRU"或"把常数改小"的实现改不动这两列的斜率**——这就是判据 1 要的"行为句"。
  >
  > **交读数时请把两列一起交**（改之前 / 改之后），并写清是**同一台机器、同一份夹具**。

- [ ] **Step 2: 失效时机改成"提交点真的换了"**（spec §4.6.2 的裁定）

  按裁定做：新增节点/向量 id 先进**内存增量表**，读的那一侧**先查增量、再查已读的那份**；
  **两个缓存都只在 `commit()` / `rollback()` 时失效**——它们**都是被测到的热路径**。

  > **两个缓存不是"长得一样"，是同一个病，但增量表的可见性不同——那一处不同是正确性**：
  >
  > * `_nodes` 的增量**只服务分配**：同一个身份在一批里出现两次 ⇒ **只分配一个节点号**
  >   （去掉"追加就失效"之后，只看缓存会给它分配第二个号，而节点号是身份、重复即损坏）。
  > * `_vector_ids` 的增量**必须对读侧可见**：`vector_live_rows()` 要看得见**本批已追加的
  >   那些行**。否则同一身份在一批里写两次时，第二次的 `_append_vector`（L1709；**Task 18 之后实测 L1717**）只看
  >   **已提交**的那一份、找不到"原来那一行" ⇒ 不记死它 ⇒ **提交后这个身份在向量投影里
  >   有两行活行，直接违反 I-MODEL**。
  >
  > **两条判据各钉一个，缺一不可**：
  >
  > 1. 同一身份在一批里出现两次 ⇒ **只分配一个节点号**；
  > 2. 同一身份在一批里写两次 ⇒ **提交后向量投影里恰好一行活行**（I-MODEL 原话）。
  >    第 2 条**必须能杀掉"缓存只看已提交状态"的实现**——那正是"照性能直觉去改"最可能
  >    写出来的那一版：**性能对了、不变量破了**。
  >
  > 读数（`scripts/measure_line5_task17_node_map.py`，口径：数"真的读盘并解析整张表"的次数；
  > 本轮**独立复跑、逐项相同**）：边 25/50/100/200 ⇒ 节点表 reads **50 / 100 / 200 / 400**、
  > lines **1 225 / 4 950 / 19 900 / 79 800**；只有实体 20/50 ⇒ 向量清单 reads **20 / 50**
  > （节点表 0）。**`_vector_ids` 也是热的**：N 次 `put` ⇒ N 次整表重读。
  > （本条推翻了"`_vector_ids` 是另一个决定、先别改"那个判断：I-MODEL 已经把那个语义
  > 决定做完了，见 spec §4.6.2。）

  两条必须同时成立的判据（少一条都会被错实现过掉）：

  * **不能变慢**：Step 1 那条计数判据从 `E` 降到 ≤ 常数（两个缓存各一条）；
  * **不能变脏**：`put_edge` → **提交** → 下一批再取同一个节点号，**必须**拿到同一个号；
    **`rollback` 之后**，未提交的那些节点号**必须**不可见（增量表要跟着回滚清掉）。
    **只测前者是恒真的**：一个"永不失效、永远用旧缓存"的实现照样让第一条绿。

- [ ] **Step 3: `put_many()` 批提交**（spec §4.6.1）

  接口形状（**先核 `put` / `put_edge` 的真实签名再定**）：一批实体共享**一次**提交点，
  而**原子单元仍然是一个实体**。三条判据：

  * **一批之内**：N 个实体、每个的三个投影都在（复用 Task 9 那套 I-MODEL 读数）；
  * **中途失败** ⇒ **N 个实体全不在**（不是"前 k 个进了"）——这条要**真的注入一次失败**
    （比如第 k 个实体给一个 `put` 必拒的输入），不是"看代码觉得会回滚"；
  * **提交次数**：N 个实体只换**一次** `commit.json`（口径：数提交点被替换的次数，
    或数 `os.replace` 的次数）。**只断"数据对了"是不够的**——那样一个"逐个提交"的实现
    照样全绿，而它正是本 Task 要消灭的东西（`7410` 次 fsync → 一次一批）。

  > ### ⚠️ 已按 G121 就地改正（三条：批里必须有边 / 别写成循环 `put` / 哨兵）
  >
  > ### 实施时定的接口形状（Task 17，2026-10-01 —— 只有 G 条目里的话别人看不到）
  >
  > * **三个操作类型**：`PutOp`（一个实体及其**全部**投影）/ `RowOp`（**只写行投影**，
  >   裁定① 的装载路径用它）/ `EdgeOp`（一条边）——三个 `NamedTuple`，
  >   **分别与 `put` / `put_row` / `put_edge` 同形**，各带一个 `fail_after` 钩子。
  > * **两个口径**（缺一条读数就会被读错）：
  >   ① **计数落到"项"上，不是落到"调用"上**——"一个实体一次提交"在批里问的是
  >   "**每一项都是一个实体**"；落到调用上的话，批化之后 `put_many` 只被调 2 次而实体有 7410 条，
  >   **判据会变成恒假**；
  >   ② **`_write_commit` 被调用几次**（= `commit.json` 被 `os.replace` 几次）才是
  >   "**批到底有没有真的批起来**"那个**不可伪造**的读数——数据对了、索引对了、
  >   `verify()` 全绿，一个"逐个提交"的实现**照样全绿**，而它正是这个 Task 要消灭的东西
  >   （真库 **11525 笔 → 2 笔**）。
  > * **判据 4 的口径史**（三个形态，脚本里都写着）：`put` == 实体数（Task 14 原话）
  >   → `put` + `put_row` == 实体数（Task 19 裁定① 之后）→ **批里的实体项** == 实体数（本 Task）。
  >   **判据的意思一个字没变**："每一个实体都真的经过一次『写一个实体』的入口"。

  > **1. 一个批必须能同时装实体与边**（spec §4.6.1 的判据原话）。真库提交点成本有**两半**：
  > 7410 条实体 + 4115 条边（`put` 31.3 ms、`put_edge` 21.5 ms）。**只批实体的话，边那一半
  > 仍要付 4115 笔**，而 `O(E×N)` 的现场**恰恰就在边那条路上**（G119 现象六 / G121 现象六）。
  > 判据：**一批之内 N 个实体 + M 条边 ⇒ 提交点只换一次**。
  > ⚠️ **这个批里必须同时有边**——只放实体的批会让"半批"的实现**照样全绿**。
  >
  > **2. `put_many` 不许写成"循环调 `put`"——理由是 N 笔提交，不是撞哨兵。**
  > 实测（探针脚本，3 次 `put` + 3 次 `put_edge`）：
  > `py` 每次调用之后 `store._pending` **都是空的**（`_commit_atomically` 在
  > `multimodel.py:1442` 清掉它），6 次调用成功、**提交点被写了 6 次**。
  > 所以"循环调 `put`"**不会**报"上一笔写事务还没结束"——它撞的是**本 Step 第 3 条判据**
  > （提交次数）。**另外一条实测的旁证**：生产载入器现在就是循环调 `put`（7410 次）与
  > `put_edge`（4115 次），真库迁移四条判据全过。
  >
  > **3. 哨兵仍然一条不许放宽，而它拦住的是"外层再开一笔"那种写法。**
  > `_begin()`（`multimodel.py:1397`）在 `_pending` 非空时抛
  > "上一笔写事务还没结束（提交或回滚）——一次只能有一笔在飞"，既有用例
  > `tests/test_unified_commit.py:989`（`test_a_nested_write_transaction_is_refused`）
  > 钉着它。所以两条正当的路是：**抽一个不提交的内部函数共用**（`_put_no_commit()` 之类，
  > 关键路径仍各自 `_begin()` 一次、`_commit_atomically()` 一次），或**加 batch 标志**，
  > 但必须**证明用户仍然开不出第二笔**（哨兵语义一个字不变）。
  > **反面**：`put_many` 里先 `self._begin()` 再调 `self.put(...)` ⇒ **第一次就撞哨兵**
  > （`put` 自己也会 `_begin()`），不是"第二批才撞"。

- [ ] **Step 4: 迁移脚本接上批提交 + 真库尺度复核**

  > ### ⚠️ **别把 Task 20 刚加的 `seal=True` 弄丢**（2026-10-01 补，跨 Task 的坑）
  >
  > Task 20 把迁移脚本的装载调用抽成了 **`migrate_into(store, raw_dir)`**
  > （内部一句 `load_all_multimodel(store, raw_dir, seal=True)`），
  > 而**本 Step 要改的正是同一处**（改用 `put_many` 批提交）。
  >
  > **风险很具体**：重写那条装载路径而**没带上 `seal=True`** ⇒ 生产库**又变回"没有派生邻接"**——
  > 而**三处都不会报错**（读路径退回扫边段、`verify()` 不把"未封存"算缺口、
  > 迁移的四条判据没有一条问派生邻接在不在）。
  > **那正是 Task 20 花了一整个 Task 修掉的那个"全绿的空缺"，会在一个"无关"的改动里悄悄回来。**
  >
  > **判据**：改完之后真库上仍然要有 **`follow.out` / `follow.in` 各 91,980 字节**
  > （`reports/p11_multimodel_experiments.md` §54 的读数），并且
  > `tests/test_loader_seal.py` 里那几条生产路径判据（`migrate_into` 真的封存 /
  > `main()` 真的走它 / 演示脚本端到端）**一条都不许放宽**。

  > ### 真库那一趟走 **A：新库留到 `build/mm_real_t17`，不覆盖 `build/mm_real`**（2026-10-01 裁定）
  >
  > **理由不是保守，是 A 多给一条判据**：留着旧库 ⇒ 盘上**同时有两个真数据库**
  > （一个**批化之前**、一个**批化之后**）⇒ **"批化没改变库的形状"可以逐项比** ✓。
  > 单看一个新库，那 23 条向量不在，**你无法判断**那是 Task 19 裁定① 的效果、
  > 还是批化顺手弄丢的。
  >
  > **比什么**（就用现成的读数，不另立装置）：七张表行数、`verify()` 的五个字段、
  > `node_count`/`edge_count`/`vector_rows`、以及**每一个文件的字节数**。
  > **哪些相同、哪些不同都要写出来**——**"不同"也是结论**（要能解释为什么）。
  >
  > **主控已经比过一遍**（`reports/p11_multimodel_experiments.md` §60）：29 个文件对 29 个、
  > **26 个逐字节相同**、3 处差异各有解释（`schema.json` +121 = 新加的 `vector_text` 段；
  > `vectors.ids` −1,072 与 `vectors.seg` −11,776 = **同一个数 23**，而 `11,776 ÷ 23 = 512`
  > = 128 维 × 4 字节 ⇒ 少的确实是**整条整条的向量**）。
  > **实施者那一份是独立复核**（两条路得出同一个结论才算核过）。

  `scripts/migrate_line5_task14.py` 改用 `put_many`。真库那一次**不放进默认套件**，
  但**要实跑一次**并把新读数写进报告：改之前的 **337.4 秒 / 提交点被替换 11525 次**（Task 17 实测，2026-10-01，临时目录 + 同一份 `data/relational.db`；**431.6 秒是 Task 14 那一次**，别把两个数当成一个）vs 改之后的
  （**两个数都要写，口径写清是同一台机器、同一份 `data/relational.db`**）。
  如果实测没有明显变快，**如实写"没有变快"**——那说明根因不止一个，那本身是结论。

- [ ] **Step 5: 变异测量 + G 条目**

  变异至少覆盖：增量表查了但不合并 / 缓存永不失效 / 回滚不清增量 / `put_many` 逐个提交 /
  `put_many` 失败时不回滚。**每条都要证明真的被加载**（`inspect.getsource` + `sentidb.__file__`），
  反向 canary（纯注释）必须存活。

  > ### ⚠️ G 编号：**别照抄"接着 G121 往下编"**（2026-10-01 改）
  >
  > 这句写的时候是对的，现在过期了：**G122 = Task 18、G123 = Task 19、G124 = Task 20**
  > ⇒ 你大概率是 **G125**。**动手前先数一遍计划里最后一个 G 号**——
  > 一个"当时对的引用"过期了不会自己报错，而撞号会让两条记录变成一条。

  > ### ⚠️ 变异脚本**必须支持 `--check`**（§47 那条约定）
  >
  > 本线的约定是：每份 `scripts/mutation_line5_task*.py` 都支持 `--check`
  > （**只核锚点、不动任何字节**，且跑之前要求被改的源文件在 git 里干净）。
  > **14 份老脚本都支持，而 Task 18/19 那两份没跟上**（Task 20 正在补）——
  > **别再添一份没有 `--check` 的**：没有它，下一个人改到被锚点引到的那几行时，
  > 只能真跑一遍才知道装置还能不能用，**而真跑会改源码**。
  >
  > **另外一条同源的口径**（Task 19 实测）：**锚点是源码文本的快照**，改到被它引到的行就会失效；
  > 而失效的表现是 **`CANARY-FAILED`（骨架错误）**，**不是"变异存活"**——
  > **两者混起来会得出正好相反的结论**（G118 的 M04 就是这么一次）。
  > 同理：**夹具里出错（`2 errors`）不算骨架错误**，只有 `no tests ran` / `ERROR collecting` 才算。

---

## Task 18: hash 的维度**按库记录的那个建** —— 让 `mm-hybrid` 查得动任何维度的库

> **编号是写入顺序，不是执行顺序**：本 Task 在 **Task 16（核验 + 合并）之前**执行。
> 它与 Task 17 **没有依赖关系**，两个都是小任务，谁先做都行。
>
> ### 这个 Task 的由来：装上门面之后才**看得见**的一处"同一件事两份状态"
>
> 实测（G121 现象四）：拿 `scripts/migrate_line5_task14.py` 迁出来的真库敲门面，
> **退出码 1**——`查询向量有 512 维，而这个库的向量空间是 128 维`。根因是 **hash 的维度
> 被两处各定了一次**：真库跟着 `loader` 的默认（128，`commit.json` 的 `vector_dim`），
> 而 CLI 的 `--embedding hash` 跟着 `cli.HASH_DIM`（512）。**这正是 spec §1.2 那条病的
> 又一个形态**——而且它**穿过了 Step 1 那道模型名闸**：两边的类名都是 `HashingEmbedding`，
> 闸放行；真正拦住它的是另一个检查（`_check_vector_dim`）。**记了名字、没记维度，
> 那道闸对这一格就是瞎的。**
>
> ### 裁定：**库是权威**（`HashingEmbedding` 的维度是"选择"，`BgeEmbedding` 的维度是"模型的事实"）
>
> * `--embedding hash` ⇒ **按库记录的那个 `vector_dim` 去建 hash 模型**（调用方不该猜）；
> * `--embedding bge` ⇒ 维度由**模型**定；与库不符时**报错并说清两个数**
>   （"这个库是 N 维，bge-small-zh 是 M 维"）。
>
> **为什么不是"把迁移改成 512"或"给 `--embedding` 加维度参数"**：那两条都要**改一个
> 已经记录在案的口径**（Task 13 的 `DIM = 128`、Task 14 的迁移口径、`cli.HASH_DIM = 512`）。
> 这一条**一个数都不用改**，只是让**查询侧去读库**——向量空间是**库的属性**，
> 不是调用方的默认值（spec §1.2 的"一个库一份身份"）。

- [ ] **Step 1: 先核接口（**别猜**）**

  现在 `_cmd_mm_hybrid`（`cli.py:1752`）是**先建 embedding、再开库**：
  `store = MultiModelStore(args.store, embedding=_embedding(args.embedding))`（`cli.py:1773`）。
  要改成"先拿到库的维度、再按它建 hash 模型"。**先核清三件事**：
  > **⚠️ 上述坐标与"现在"这个时态都已过期（G122）**：Task 18 之后 `def` 在
  > **`cli.py:1828`**、带模型开库在 **L1864**，而且顺序已经改成"先读库（L1859）、再建模型、
  > 再带模型开库"。这一段保留的是**动手之前的现场**。

  * `MultiModelStore` **有没有公开的维度读取口**——实测（G121 现象七）：**没有**
    （维度在 `_committed.vector_dim` / `_current_dim()`，都是私有的——后者 **Task 18 之后实测在 `multimodel.py:1637`**）。
    所以要么用它、要么补一个只读属性；**补属性时不要碰提交/追加那一片**。
  * **库从没写过向量**时 `vector_dim is None`（`_Committed.vector_dim` 的默认值）——
    那时 hash 该退回哪个维度？**先定口径再写代码**（`cli.HASH_DIM` 是现成的那个）。
  * 打开两次（先不带 embedding 读维度、再带上打开）与打开一次后设 `store.embedding`
    **不一样**：后者会让 Step 1 那道**模型名闸一次都不跑**。见 Step 3。

- [ ] **Step 2: 判据 1 —— 同一个库，128 维与 512 维**都查得动**

  建两个小库（同一批行、只有维度不同），`mm-hybrid --embedding hash` **两个都要退出码 0**
  且都能给出 k 条。⚠️ **只测一个维度是恒真的**：只建 512 维那个库的话，一个"永远按
  `cli.HASH_DIM` 建模型"的实现照样全绿——而它正是现在这个 bug。

- [ ] **Step 3: 判据 2 —— `--embedding bge` 不许静默**

  维度不符时给一句**带两个数**的错（"这个库是 N 维，bge-small-zh 是 M 维"），退出码非 0。
  ⚠️ **这一条必须能杀掉"打开时不传 embedding、事后直接赋值"的实现**：那样写的话
  **Step 1 那道模型名闸会被绕过**——既有用例
  `tests/test_mm_facade.py::test_mm_hybrid_refuses_the_wrong_model`（打桩的假对象，
  类名不同 ⇒ 开库当场报错）**必须仍然绿**，**一条不许放宽**。

- [ ] **Step 4: 变异测量 + 报告读数**

  变异至少覆盖：hash 恒按 `cli.HASH_DIM` 建 / 维度读成常量 128 / bge 那条不报错。
  **每条都要证明真的被加载**（`inspect.getsource` + `sentidb.__file__`），反向 canary 存活。
  跑完把**真库那条命令**的读数（`build/mm_real/mm` + 真 follower）写进
  `reports/course_report.md` §11.7 与 README 那一节——**现在那里写的是"跑不通"，
  修好之后要把那一段改成实测能跑通的输出**。
  > **⚠️ 就地改正（G122）：这句话原写的是"（不许留着旧结论当'历史'）"，它与派单那句
  > "**保留一句'修之前是这个错'（历史不能抹）**"冲突，而派单那句是对的。**
  > 该禁的不是"留旧读数"，而是**拿旧读数当现状**——读者会以为今天仍然跑不通。
  > 处置（实测过）：README 与 `course_report.md` §11.7 两处都写成
  > "**修后输出**（读数原样）+ 一块**明标'修之前'**的旧读数"。

---

## Task 19: 没有文本的实体**不该有向量**；零向量在扫描时**跳过**、点名时**报错**

> ### 由来：在生产库上跑三种顺序时撞出来的（spec §6.2 已裁定）
>
> 生产库上 `graph_first` 与 `relational_first` 都跑得通（结果逐条相同），
> **而 `vector_first` 直接抛**：
>
> ```
> ValueError: 零向量没有方向，余弦相似度无定义（库里这条向量全是 0）
> ```
>
> 探针逐条数出来：**向量全 0 的实体 23 条**，而这 23 条**恰好就是**三个文本列
> （`body_text` / `title` / `excerpt`）**全空**的那些（**6 条 answer + 17 条 pin**）。
> 链条：`loader` 对**每一个**可向量化 kind 的实体都算向量（`loader.py:631-632`，不看文本是否为空）
> ⇒ 空文本的 hash 向量**全 0** ⇒ `vector_first` 走全库时撞上它。
>
> **旁证**：Task 13 的测量脚本**恰好**用 `WHERE body_text <> ''` 绕开了这一格——
> 洞一直存在，只是被那个 WHERE 挡住了（同一个 WHERE 的另一半影响见 §29）。

- [ ] **Step 1: 装载路径不再给"没有文本"的实体算向量**

  **先例（不是新规则）**：`loader.contents_rows()` 的 docstring 与代码**本来就**只收非空正文
  （`loader.py:654-656`：`if not body: continue`）。裁定 ① 与它**同一条口径**——
  "没有文本 ⇒ 不进那张表"，向量投影只是同一句话的另一个落点。

  ⚠️ **一处必须处理的接口约束**（已核）：`put` 对 `VECTORIZABLE` 的 kind **缺向量即报错**
  （**`put` 里那句「缺向量即报错」**——**引名字不引行号**，见下面那条坐标口径；Task 19 实测：它现在是 `multimodel.py:1309`，而计划原引的 1250-1251 已经漂了）⇒ 装载路径**不能**再写 `put(..., vector=None)`。
  两条正当的路：**走 `put_row`**（只写行那一份），或**给 `put` 一个显式的
  "这一条没有文本"的口径**。选一条并写清理由。

  **走 `put_row` 这条已核可行**（**`put_row` 这个方法**——同样不写行号）：它**也是一次提交**
  （它的 docstring 原话："**这一条也是一次提交**（`commit.json`）"）、
  **会更新它身上每一个索引**、同一个身份写第二遍是"换掉"。
  所以"空文本的实体走 `put_row`"**不会破坏"一个实体一次提交"那条语义**。
  另：空文本的实体按裁定 ① 本来就没有别的投影要落（向量不给、节点号只在它出现在边里时才分配），
  所以"只写行那一份"在这里不是妥协。

  > ### ⚠️ 这一半还有**第三处**：口径本身要落盘（2026-10-01 执行者实施时撞出来的，spec §6.2.1）
  >
  > **"有没有文本"这件事，写侧与校验侧是在两个进程里各判一次的**：写侧（装载器）用
  > `MM_VECTOR_TEXT` 那一列判；而 `verify()` 是**打开库的时候**跑的，**看不到装载器当时用的是哪一列**。
  > 两份口径各判各的 ⇒ 迟早不一致，而表现是"**写侧按 A 判、校验侧按 B 放行**"——**静默**。
  >
  > **裁定**：建库那一刻把"每个 kind 的向量文本来源列"记进 `schema.json` 的 **`vector_text` 段**
  > （与 §4.7 的 `embedding.name` **同一个时机、同一条理由**：一份口径活在代码里的常量上，
  > 而另一个进程需要它 ⇒ **它必须落到盘上**）。
  >
  > * **老库没有这一段**（空字典）⇒ 校验**退回今天的行为**（可向量化就要有向量行），
  >   而装载器在**真要跳过**一条没有文本的实体时**当场报错**——
  >   **不让"写侧按 A 判、校验侧按 B 放行"落地**；
  > * **`VectorProjection.contains()` 回答的是"向量投影里有没有这一行"这个事实**，
  >   **不是**"这个实体欠不欠向量"。**两件事混起来**，"有文本、却没算向量"的实体会被
  >   当成"没有文本"**静默放行**——而那正是这条不变量**唯一要抓的东西**。

- [ ] **Step 2: `verify()` 不要求"没有文本的实体"有向量**（裁定 ① 的另一半）

  > ### 这一条我写错了：**不是「必须同时改两处」**（Task 19 实测推翻，2026-10-01）
  >
  > 我原来写的是「**必须同时改两处**：逐实体的『该有哪些投影』（`:2496`）+ 缺口汇总（`:2318`）」。
  > **实测：只改缺口汇总那一处就够**（提交 `31dea13` 全绿）。
  >
  > **而 `_unverified` 那一处（原 `:2496`）改不得**——它问的是
  > 「**这个 `kind` 有没有接上向量投影的提供者**」，**与具体实体无关**：
  > 按实体改会让 `unverified` **少报一整类**（「这库还没有一条向量」再也说不出来），
  > 而 `test_i_model.py::test_expected_projections_agrees_with_the_identity_registries` **钉着按 kind 的那张表**。
  > Task 19 补了一条用例把它钉住：`test_expected_projections_is_still_per_kind`。
  >
  > **我那句「只改一处会当场报缺口」也不准**：真正会当场报缺口的是**「只做装载侧、校验侧不改」**——
  > 实测输出：`1 条实体缺投影：answer:12 缺 vector`（变异 M08 复现同一条）。
  > **所以正确的说法是**：**校验侧必须改的是「缺口汇总」那一处；逐实体那一处不是「也要改」，而是「不许改」。**

  **落点（引名字）**：`verify()` 里生成缺口的那一处（`gaps.append(Gap(current, tuple(missing)))`）。

  **判据**：一个 `body_text` 为空的 answer 装载之后——
  **没有向量行**，且 `verify()` 的 `gaps` 里**没有它**（`ok` 仍为真）。

- [ ] **Step 3: `vector_first` 跳过全 0 的向量**（裁定 ②，鲁棒性那一层）

  落点：`multimodel.py:2033-2036`（`for key in self.vector_live_rows(): _cosine(query, self.get_vector(key))`）。
  跳过**全 0** 的向量——"没有方向的向量"在相似度检索里**不可能是候选**，
  **跳过是语义精确的**，不是"容忍坏数据"。这同时是给**已经存在**零向量的库的出路。

  **判据**：构造一个含零向量的库 ⇒ `vector_first` **跑得通**（不抛），
  且那条实体**不出现在结果里**。

- [ ] **Step 3b: `_score` 也要跳过"打不了分"的候选**（⚠️ **2026-10-01 补，范围扩大**）

  > **这一条是 Task 19 执行者在动工前实测出来的**：我原来的论证（"②单独会让另外两条路
  > **把它当候选**、于是三种顺序结果不同"）**机制是错的**——实测 ②单独时，另外两条路在
  > `_score` 里**当场抛**"零向量没有方向"；①+② 之后它们**照样抛**（换成"却没有向量可取"）。
  >
  > **所以只做 ①② 的话，"三种顺序结果相同"并没有被修好——分歧只是从 `vector_first`
  > 搬到了另外两条路。** 而那条判据是这个 showcase 的核心。

  **落点**：`_score`（`multimodel.py:2001` 起）——它在调 `_cosine` **之前**先看这个候选
  **能不能打分**（取不到向量 / 向量全 0 ⇒ **跳过**）。

  ⚠️ **`_cosine` 自己那两句 raise 一个字都不许动**（`multimodel.py:497-500`）：
  它是"零向量没有方向"的**唯一权威**，裁定 ③ 依赖它。`_score` 是**在它之前**排除候选，
  **不是**把 `_cosine` 改成不抛。

  **判据（这才是这条裁定真正要的读数）**：在**含"空文本且赞同数达标"实体**的夹具上，
  **三条路都跑得通，且三条的 10 条结果逐条相同**（那条实体**三条路都不出现**）。
  四组配置各留读数：**原样 / 只② / ①+② / ①+②+`_score`**——前三组都会失败，
  **第 4 组才是"修好了"**。

- [ ] **Step 4: 裁定 ③ 的落点 —— 正确的二分是"排序路径跳过" vs "查询向量自己是零向量 ⇒ 报错"**

  > **⚠️ 这一条我改了两次，两次都是执行者核出来的**：
  > ① 我最初写"`get_vector(零向量的 key)` 仍然 raise"——**错**：它只读字节、不调 `_cosine`
  > （探针把 3720 条全读了一遍、含那 23 条，一次都没抛）。
  > ② 我改成"点名那条路是 `_score`"——**也错**：`_score` 正是 Step 3b 要让它**跳过**的那一处。
  >
  > **根因**：我把"点名"当成了一个真实存在的路径，而**实际只有两条路**。数一遍调用点就清楚：
  > **`_cosine` 全仓库只有两个调用者**——`multimodel.py:2068`（在 `_score` 里）与 `:2086`
  > （在 `_vector_first` 里）。**两条都是排序路径。**

  **正确的三分（`multimodel.py:285-306` 的 `_check_vector` 只校验形状、不校验方向，
  所以"查询向量是零向量"只能由 `_cosine` 拦）**：

  | 路径 | 该怎样 | 钉它的是谁 |
  |---|---|---|
  | **排序路径**：`_score` / `_vector_first` 遇到库里零向量 | **跳过**（裁定 ② + Step 3b） | Step 3b 的四组配置读数 |
  | **查询向量自己是零向量**：`hybrid(vector=[0.0, 0.0], …)` | **报错**（"查询向量是零向量"） | **既有用例 L667-668**（`test_a_zero_vector_is_refused_instead_of_scoring_zero` 的第三块） |
  | `_cosine` 被**直接调用**（单元级） | **报错**（两侧都管） | **既有用例 L662-665**（同一用例的前两块） |

  **判据**：**`_cosine` 那两句一个字没改**；上表后两行**照旧抛**；
  而**库里零向量在排序路径上不再抛**（那半条断言按 Step 4b 的三条件**取代**）。

- [ ] **Step 4b: 用例改动的**规矩**——"取代"不是"放宽"**（⚠️ 2026-10-01 补）

  本 Task 会撞上**两条钉着旧行为的既有断言**（`test_put_is_called_exactly_once_per_entity`、
  `test_a_zero_vector_is_refused_instead_of_scoring_zero`，Step 3b 之后还要加
  `test_it_refuses_a_candidate_that_has_no_vector`）。**纪律"不许放宽既有用例"从没说过
  "当裁定故意改变行为时怎么办"**——今天撞上了，所以把规矩写死：

  > **取代**一条断言必须同时满足三条，**缺一条就真的变成放宽**：
  > ① **保留它其余的每一条断言**（一个字不动）；
  > ② **新断言钉住新裁定的全部后果，且不少于旧的**；
  > ③ **在用例里写明"这条断言被 spec §6.2 的裁定取代"**，并写出旧读数——
  > 否则下一个人会以为是有人放宽了它。

  实测两种处置都不是放宽：`test_put_is_called_exactly_once_per_entity` 是**加强**
  （把 `put_row` 也包进计数器、断言改成"`put` + `put_row` == 12"、**再新增**一条"`put_row` 恰好 1 次"）；
  零向量那条是**取代**（按上面三条件）。

- [ ] **Step 5: 判据 + 变异 + G 条目**

  判据：Step 2 / 3 / 3b / 4 各一条（**Step 3b 那条是三条路结果逐条相同**）。
  变异至少覆盖：给空文本实体照旧算向量 / `verify()` 仍然要求它有向量 /
  `vector_first` 不跳过（照旧抛）/ `_score` 不跳过（照旧抛）/ 把裁定 ③ 一起做掉
  （`_cosine` 也改成不抛）。**每条都要证明真的被加载**
  （`inspect.getsource` + `sentidb.__file__`），反向 canary（纯注释）必须存活。

  **另外**：三种顺序的**结果必须逐条相同**——这条判据要在**含"空文本且赞同数达标"的实体**
  的夹具上跑（那才是 ① 真正起作用的地方；真数据那 23 条的赞同数是 0×19/1/1/3/17，
  **没有一条 > 100**，所以真数据恰好掩盖了"② 单独不够"）。

---

## Task 20: 装载完成的库**必须真的把派生邻接建出来**（`seal_graph` 零调用方）

> ### 由来：第四次"建了没有调用方"（spec §5.3.2 已裁定）
>
> 生产库的图侧**只有 `follow.edges`**，没有 `follow.out` / `follow.in`。
> 根因：CSR 是**封存时构建**的，而 `seal_graph`（**方法名，不写行号**——那个行号两小时内从 1331 漂到 1384 再到 1387，见 Step 1 那条坐标口径）
> **在生产路径上零调用方**（`git grep -n "seal_graph" -- src/ scripts/` 只有定义那一行）。
>
> **三处都不会报错**（读路径退回扫边段、`verify()` 不把"未封存"算缺口、
> Task 14 的四条验收判据没有一条问派生邻接在不在）⇒ **一个全绿的空缺**。

- [ ] **Step 1: 给 `load_all_multimodel` 一个显式开关**（落点：**`counts["puts"] = puts` 那一行的前面**——⚠️ **别照行号找**，见下）

  ```python
      counts["puts"] = puts
      return counts          # ← 封存调用加在这两行之前
  ```

  > ### ⚠️ 坐标口径：**能引名字就不引行号**（2026-10-01 补，本条自身就是反例）
  >
  > 本 Step 原来写的是"落点：`loader.py:639-640`"。**Task 20 的执行者实测：那两行是
  > `_mm_placeholder(users, follower/followee)`，而 `counts["puts"] = puts` 在 `loader.py:694`**
  > ——**差 52 行**。（原因：Task 19 在同一个文件里插了代码。）
  >
  > **同一天、同一份计划里的第二处**：`seal_graph` 我写 `multimodel.py:1331`，
  > Task 20 测出 **1384**、主控复测 **1387**（Task 19 的插入又推了 3 行）——**一个行号，
  > 两个小时内三个值**。
  >
  > **所以本线采纳 Task 19 提的那条口径**（它在自己的 docstring 里就是这么办的）：
  > **能引名字就不引行号**——`load_all_multimodel` 里 `counts["puts"] = puts` 那一行、
  > `MultiModelStore.seal_graph` 这个方法名，**它们不会漂**；行号会。
  > **要写行号时，必须同时写明"这是哪一刻的读数"**（例如"实测于 `f4aab87`"）。

  **默认不封**（spec §5.3.2 已裁定）：`load_all_multimodel` **可以被调用多次**，
  默认封存会让第二次装载撞上"封存之后不许再加边"。

  > ### 实施时补的三样（Task 20 撞出来的，2026-10-01 —— 只有 G 条目里的话别人看不到）
  >
  > 1. **`MultiModelStore.edge_relations()`（新口）**：**盘上有边段的那些关系**。
  >    没有它，调用方只有两条路、**两条都坏**：自己拼 `<关系名>` + 边段后缀
  >    （**把后缀的知识抄第二份**，G109 推论 3：两处各拼一次名字迟早分叉，而分叉的表现是
  >    "另一处建的 CSR 我没看见"，**静默**）；或者照 `EDGE_KINDS` 全体封一圈 ——
  >    后者会**真的建出**一段空边段 + 两份空 CSR，**那是装载器发明了库里没有的东西**。
  > 2. **返回值多一格 `seal_entries`**（出 + 入的条目数，没封存就是 0）：
  >    "**这次到底封没封、封了多少条**"要看得见。
  > 3. **一条判据**：**一条边都没有的装载，`seal=True` 连边段都不该建**
  >    （`edge_relations() == ()`、盘上不许出现 `follow*` / `*.out` / `*.in`）。
  >    它是被**活下来的变异体 M05** 逼出来的——见 `reports/p11_multimodel_experiments.md` §55：
  >    "变异体活下来"要分辨**等价变异**（记下来当边界）与**夹具盖不住**（补夹具，真缺口）。

- [ ] **Step 2: 一次性装满的迁移脚本传 `seal=True`**

  `scripts/migrate_line5_task14.py`。判据见 Step 3。

  **`load_all_multimodel` 的调用方全表**（2026-10-01 主控 `grep` 核过，**动手前照这张表过一遍**）：

  > **⚠️ 这张表的第一版把迁移脚本记错了**（Task 20 执行者实测纠正，主控复核确认）：
  > `scripts/migrate_line5_task14.py` **不调** `load_all_multimodel`，它调的是
  > **`loader.load_all(store, RAW)`**（也就是下面判"**不该**"的那条**分派**路）。
  > 所以"给迁移脚本传 `seal=True`"在现状下**写不出来**——`load_all` 没有 `seal` 参数。
  >
  > **裁定（主控批准 Task 20 的方案）**：**脚本直接调 `load_all_multimodel(store, RAW, seal=True)`；
  > `load_all` 保持纯分派、不封存。**
  > **不要**给 `load_all` 加一个转发的 `seal`——那会让"分派"这个角色开始有观点，
  > 而下一个调用方会以为**封存是默认行为**。

  | 调用方 | 该不该传 `seal=True` |
  |---|---|
  | **`scripts/migrate_line5_task14.py`（真库那条路）** | **该**——它就是"一次性装满"。**但它今天走的是 `load_all` 那条分派路**，所以要改成**直接调 `load_all_multimodel(…, seal=True)`**（见上面那条裁定） |
  | `scripts/make_mm_demo.py`（README 那个秒级小库） | **该不该，请裁定并写清理由**：它是"一次性装满"，但它同时是 README 里贴输出的那个库——**封存不改变查询结果**（读路径从扫边段换成 CSR，答案一样），所以 README 那段输出**不该因此变**；但演示库"与生产同形"本身有价值。**两条都行，但要在 G 条目里说清选了哪条** |
  | `loader.load_all`（按 store 类型分派的那一处） | **不该**——它是分派，不知道调用方是否装完（**这条现在更重要了**：迁移脚本正是从这条路进来的） |
  | `tests/test_multimodel_textless.py` / `test_mm_facade.py` / `test_oracle.py` / `test_unified_commit.py` | **默认 `seal=False` 就不受影响**——这正是"默认不封"要保护的东西 |

  **`seal_graph` 的调用方全表**（同一口径）：**只有 `tests/test_unified_commit.py`**
  （`:887` / `:981` / `:1038`）——**生产路径上零调用方**，这就是 Task 20 要修的那件事。

- [ ] **Step 3: 判据（两条，各钉一件事）**

  * **装载完成的库，盘上必须有两张派生邻接**，且它们与边段**逐条相符**
    （复用 Task 6 已有的对拍读数，**不另立一套**）；
  * **未封存的库仍然能加边**（证明"默认不封"是真的，而不是"封了也能加"）。

- [ ] **Step 4: "`verify()` 要不要报未封存"——**已裁定**（2026-10-01，主控读代码时发现它早就在代码里答过了）**

  **裁定是两句话，缺一句都不行**（spec §5.3.2 已写）：

  1. **`verify()` 不把"未封存"报成缺口**——一个**还在追加边**的库没有 CSR 是**正常状态**，
     报它会让那种库天天报错。**依据**（实测 `graph_gaps`，`multimodel.py:2989-2991`）：

     ```python
     if not segment.sealed:
         # 还没封存：CSR 本来就该没有，这不是缺口。
         return ()
     ```

  2. **但"装载完成"必须真的去封存**——那件事由**装载路径**负责（Step 1 的显式 `seal=True`），
     **不是由 `verify()` 负责**。

  **两句话合起来才闭合**：把"装载完了却没封存"这件事**在源头消灭**（装载方封存），
  而不是**在事后报出来**（校验方报警）。

  **这一格为什么能一直全绿**（值得写进 G 条目）：**校验器只问"封存过的那些对不对"，
  而没有任何人问"该封存的封存了没有"**——后者是**装载方的责任**，而它直到本 Task 才有归属。

  **所以本 Step 要做的不是"裁定"，是"把这条裁定写进 G 条目并补判据"**：
  判据见 Step 3 那两条（装载完成的库有两张派生邻接 / 未封存的库仍能加边）。

  **附带读数**（同一次核实）：封存**不改变 `verify()` 的输出**——未封存返回 `()`、
  封存且 CSR 逐条相符也返回 `()`。所以 **README 里那段 `--verify` 输出不该变**——
  **落地后请核对这一条**（它与 Step 2 里"演示库封不封"那个问题共用同一次核对）。

- [ ] **Step 5: 真库复核 + 变异 + G 条目**

  真库那一次（`build/mm_real`，381.3 秒那份）**重新封存**（不必重迁：
  打开库 → `seal_graph` → 关库），并给出前后读数。

  **这条路径已核可行**（2026-10-01，主控读代码确认）：
  * `seal()`（`graph_segment.py:272-280`）**只是调 `rebuild_csr()` 再把 `_sealed` 置真**；
  * 而 `rebuild_csr()`（`:282` 起）**逐条读边段文件**重建（它的 docstring 原话：
    "事实来源是边段（spec §5.3），所以这里是**逐条读记录**，不是从内存里的端点表拼一份"）
    ⇒ **不需要当初装载时的任何内存状态**；
  * `seal()` **封存两次是幂等的**（`:275-276`）；
  * `seal()` **返回条目数**（出 + 入）——一个现成的读数。

  **读数用现成的三个计数器**（已核，`graph_segment.py`：`edge_reads` L104、
  `csr_lookups` L106、`csr_fallbacks` L107；`csr_fallbacks += 1` 在 L396 的退回分支、
  `csr_lookups += 1` 在 L400 的 CSR 分支）——**它们就是为这条判据存在的**
  （L19 的原话："计数器 `csr_lookups` / `csr_fallbacks` / `edge_reads` 就是为这条判据存在的"）。
  判据因此可以写成**不靠计时**的一条：

  * 封存**前**：查邻居走退回分支 ⇒ `csr_fallbacks` 涨、`csr_lookups` 为 0；
  * 封存**后**：同一条查询 ⇒ `csr_lookups` 涨、**`csr_fallbacks` 为 0**。

  > ### ⚠️ 我原来还写了"`edge_reads` **不涨**"——**实测不成立**（Task 20 改正，2026-10-01）
  >
  > CSR 那条路**也要把命中的那几条读出来**（`_neighbors` 的 CSR 分支对每个边号调一次 `edge_at`），
  > 所以封存后 `edge_reads` **照样涨**，涨的是**命中条数**（真库那次 **+40**）。
  >
  > **不涨的只有"读了全部边记录"这件事**——正确的判据是**读多少的对比**：
  >
  > | | 读多少条边记录 |
  > |---|---|
  > | 退回扫边段（未封存） | **E**（全部） |
  > | 走 CSR（封存后） | **k**（命中几条读几条） |
  >
  > **我那句是从"CSR 是索引，索引不该读数据"推出来的**——而我没有读过 `_neighbors` 的 CSR 分支。
  > **推理出来的判据要回到代码里核一遍**：这一线里"从道理推出一个数"栽过不止一次。

  另外给出盘上读数：**`follow.out` / `follow.in` 从"不存在"变成多大**。

---


## Task 16: 完成标准逐条核验 + 合并

> ## 这一节在本线交付完之后**被补过两条 Step**（Step 1 与 Step 3），
> ## 理由是一条实测出来的、**同形状发生过两次**的偏离
>
> **第一次**（线 4）：计划承诺过 `btree_file.py`，docstring 写着"已在计划末尾列为后续项"，
> **而计划末尾并没有列它**——那处偏离后来是被 `scripts/check_doc_references.py` 扫出来的
> （原文见本计划 L657）。
>
> **第二次**（线 5）：本计划的**改动面表**（L117）白纸黑字写着
> `src/sentidb/cli.py | 多模型查询入口 + verify`，L118 还写着 README "命令实跑"——
> **而 14 个 Task 里没有一条以它为交付物**（`cli.py` 唯一一次被改是 Task 12 改一行 import）。
> 于是 14 个 Task 全部"交付完毕"时，showcase **只有测试调用方**：
>
> ```
> git grep -n "MultiModelStore" -- src/sentidb/cli.py src/sentidb/web.py   # 0 行
> ```
>
> **而那一刻全量用例是 `1983 passed`——绿灯全亮。**
>
> 两次偏离的成因是同一个，而且更刺的是：本计划的**判据原则第 2 条**就是
> "建了的东西必须有调用方判据"。14 个 Task 把它用在了库**里面**（B+ 树必须有调用方、
> CSR 必须有调用方），**唯独没有用在这座库本身上**——**原则没错，是用低了一层**。
> 下面 Step 1 与 Step 3 就是把这两件事补成**动手就能做、不用靠记性**的检查。

- [ ] **Step 1（**先做这一步，它是核验的前置**）：`## 完成标准` ↔ Task 映射表**

  做一张两列的表，**每一条完成标准都必须写出它落在哪个 Task 号上**：

  ```
  | 完成标准原文 | 落在哪个 Task | 那条 Task 的读数在哪 |
  ```

  **判据：表里出现"没有 Task 号"的条目 = 这条承诺没有排产，当场就是缺陷**——
  哪怕它的读数碰巧是绿的。L117 那次承诺（`cli.py` 是"多模型查询入口"）在这个检查下
  两分钟就现形：**改动面表里有它，任务清单里没有它**。

  **为什么这张表不能省**：完成标准与任务清单是两份**各自自洽**的东西，
  没有这张表就**没有任何一处**会把它们对起来——而"两份真值不一致时什么都不会报错"
  正是 spec §1.2 那条病。绿灯**不能**替代这张表：showcase 零调用方的那一天，
  1,983 条用例全是绿的。

- [ ] **Step 2: 把 `## 完成标准` 逐条变成一条可核对的读数**

  每条写"命令 + 读数 + 口径"，缺哪条就说缺哪条。**"验过了"不是读数。**
  两条新增的（本计划本轮补的）：

  * [ ] **`MultiModelStore` 有生产调用方**：`git grep -n "MultiModelStore" -- src/sentidb/cli.py`
        非空，且那条路径上**没有 content-id 桥**（判据是"它不是这条路上的一个选项"——
        断 `option_strings` + 敲上去 argparse 退 2，**不是**断 help 文本里没有这个词：
        help 里正当地写着"线 4 要一座桥、这里没有"。见 G120 现象三）
  * [ ] 旧路仍可用、旧用例一条不改（spec §4.5 的"降级"按**加牌子**执行，见 Task 15 Step 3）

- [ ] **Step 3: 调用方审计（把判据原则 2 用到最外面那一层）**

  规则：**任何新增的库 / 类型 / 机制，交付读数里必须有它的调用方数量**，口径写清：

  ```bash
  git grep -n "<新类型的名字>" -- src/
  # 口径：命中行里**不算** docstring 与注释（那是"说明书提了一句"，不是调用方）
  ```

  **判据：非注释命中 ≥ 1。** 本线这一格的实测读数是：Task 14 交付时
  `MultiModelStore` 在 `src/` 下 **0 处**（`db.py:211` 那唯一一处是 docstring），
  而 `src/` 里 `.hybrid(` 也是 **0 处**；Task 15 Step 2（`dc1e11e`）之后是 **5 处 / 1 处**。

  **这条为什么单独列成 Step 而不是并进 Step 2**：Step 2 核的是"完成标准里写了的东西"，
  而这条核的是"**完成标准自己没写、但原则要求的东西**"。上面那两条偏离都是后者——
  标准里那句话（"多模型查询在真数据上端到端跑通"）在**测试里**确实是成立的，
  所以按 Step 2 的口径它**会被判绿**。判据原则 2 存在的意义就是补这一格。

- [ ] **Step 6（编号是补写顺序，执行顺序在 Step 4/5 之前）：spec 裁定 ↔ 任务 双向映射**

  **这是第三类检查**，前两类都漏掉的那一格。规则：**spec 里每一条裁定都必须落在
  一个 Task 号上，或者落在 `## 明确不做` 里**；两边都没有 = **这条裁定没人承接**。

  ```bash
  git grep -n '^> \*\*裁定' -- docs/superpowers/specs/2026-09-29-sentidb-multimodel-architecture.md
  # 逐条过：这条裁定 → 哪个 Task 号？（或"明确不做"里哪一句？）
  ```

  **现场（这一条检查就是被它逼出来的）**：spec **§4.6**（批提交 + 缓存失效时机）
  **两边都没有**——它既没有 Task 号，也没进 `## 完成标准`。于是：
  Step 1 的映射表**看不见它**（那张表从完成标准出发，而完成标准里没写它），
  Step 3 的调用方审计**也看不见它**（审计从"已经存在的东西"出发，而它还不存在）。
  **"spec 裁定了一件事、却没人被派去做"正好落在两者之间。**
  补法 = **Task 17** + 完成标准里新增的那一条。

  为什么单独列成一条而不是并进 Step 1：Step 1 的输入是**完成标准**，
  Step 3 的输入是**`src/` 里已存在的名字**，本条的输入是**spec 里的裁定**——
  三个不同的起点，才会覆盖三种不同的漏法。

- [ ] **Step 7（编号是**补写顺序**，执行在 Step 5 合并之前）：Task → 完成标准的**反向**映射（第四类检查）**

  规则：**计划里每一个 Task 都必须能被一条 `## 完成标准` 解释，或者落在 `## 明确不做` 里。**

  > ### ⚠️ 口径**不是**"标准里有没有出现 Task 号"（本 Step 第一次真跑就栽在这上面）
  >
  > 本 Step 最初写的是"把每个 Task 号拿去完成标准区里搜"。**照那个口径跑一遍，
  > 20 个 Task 里报了 18 个"没有承接"**——**全是假警报**：完成标准区**原来那 12 条按设计就不写 Task 号**
  > （它们写的是**行为**："段表能同时承载四种段"、"一次 `put()` 落三个投影"……），
  > 而那 12 条**确实**承接了 Task 1–14。
  >
  > **所以口径必须是"这条标准解释的是哪个 Task 的交付物"——那是人工逐条过的判断，不是数 Task 号。**
  > （把"提到 Task 号"当成"有承接"，是把**代理指标**当成了**判据本身**；
  > 这正是本线反复治的那类错。）
  >
  > **实际做法**：人工过一遍，产出一张 `Task → 标准` 的表；表里允许两种"不需要标准"的例外，
  > 但**每一种都要写明理由**：① **核验/合并类的 Task**（Task 16 本身就是核验，它不需要被"验收"）；
  > ② 落在 `## 明确不做` 里的东西。

  **第一次真跑的结果（2026-10-01，20 个 Task / 15 条标准）**：**20 个 Task 全部有承接**，
  其中 Task 16 属例外①（它就是核验本身）。逐条见
  `reports/p11_multimodel_experiments.md` §43（含"哪一条标准解释哪个 Task"的全表）。

  **现场（这条检查就是被它逼出来的）**：**Task 18 有这个 Task，而完成标准里 0 处提到维度/hash**
  （口径：在 `## 完成标准` 区里搜"维度"与"hash"，命中 0；本轮实测：该区 **12 条**、
  两个词**各命中 0**）。它是 §14 那次"**spec 裁定没有任务承接**"的**镜像**——
  "**有任务，但没有验收标准**"。

  为什么单独一条：**Step 1 从完成标准出发**（查"每条标准有没有 Task"），
  **本 Step 从 Task 出发**（查"每个 Task 有没有标准"）——**同一个映射表的两个方向**。
  只查一个方向，另一种漏法就是敞开的，而两种漏法的后果不同：
  前者是"**写下来没人做**"，后者是"**做了但没人验**"。

  > **本轮已兑现**：Task 18 的标准已补进 `## 完成标准`（见那条"`mm-hybrid` 查得动任何维度的库"），
  > 并附了交付时的实测读数。**这条检查的第一次真跑结果**见
  > `reports/p11_multimodel_experiments.md` §31（第四类检查）。


- [ ] **Step 8：文档里"跑不通/不支持/已知问题"这类声称 ↔ 刚改好的行为**

  规则：**凡是在文档里写下"某条命令跑不通 / 某个功能不可用"的地方，
  在它被修好的那次提交里必须一并改掉。**

  现场：README 第 1257 行写着"**这条命令跑不出来，退出码 1**"——那句话在写下时
  （`0cbfffe`）是真的，而 `babe574` 修好之后它**变成了假话**。

  git grep -n "跑不通\|不支持\|已知问题\|跑不出来" -- README.md reports/ docs/
  # 逐条问：它指的是不是我刚改好的那个东西？

  **为什么单独一条**：这类错的形状与前面几种都不同——**它不是"写错了"，是"写对了、后来过期了"**。
  所以它**不可能**被"写的时候核一遍"抓住，只能靠**改动时的反向检查**。

- [ ] **Step 9：读数被采集时的那棵树是不是干净的**

  规则：**任何读数在采信之前，先确认采它的那一刻工作树是干净的**：

  git status --porcelain          # 空
  git grep -n "MUT" -- src/       # 空（**裸前缀**：执行者的命名是变的，见过 MUTM/MUT06/MUTR02/MUTT13M01）

  **变异测量期间的读数一律作废**——不管它看起来多合理、多像发现。

  现场：主控在 Task 18 执行者做变异测量时跑了一条 CLI 命令，得到
  "这个库是 128 维，而 HashingEmbedding 是 512 维"，**差一点写成一条发现**；
  真因是工作树里挂着变异体 `MUT06`（把 `_mm_check_dim` 的守卫反过来了）。
  它在干净的树上重跑得到的是**另一个错**（零向量那条）。

  **为什么单独一条**：前八条检查的起点分别是"完成标准 / 已存在的名字 / spec 裁定 /
  Task 清单 / 文档里的旧声称"，**这一条的起点是"读数被采集时的那棵树"**。

- [ ] **Step 4: 线 5 的实验报告（`reports/`）**

  线 2/3/4 各有 p8/p9/p10，线 5 一份没有。报告要覆盖：架构（一个引擎三种模型）、
  I-MODEL 的可校验性、showcase 的实测读数（Task 13）、真数据的迁移读数（Task 14）、
  门面的对照表（Task 15）。**每个数字连口径一起写**（§11 判据 6）。
  （**本线已交 `reports/p11_multimodel_experiments.md`**——它同时承担了 Step 1/2/3 的落点。）

- [ ] **Step 5: 合并 `feat/multimodel-engine` 到 `master`**

  线 5 至今 **100+ 个提交全部在这个分支上，一次都没合并过**——而"合并"不是收尾动作，
  它是"这套东西在主干上真的成立"的唯一证据。**合并前四查**：

  | # | 查 | 命令 |
  |---|---|---|
  | 1 | 全套用例绿 | `python -m pytest -q` |
  | 2 | 悬挂引用零 | `python scripts/check_doc_references.py` |
  | 3 | **变异残留零** | `git grep -n "MUT" -- src/` |
  | 4 | **工作树干净** | `git status --porcelain` |

  > ### ⚠️ 第 3 查必须是**裸前缀 `MUT`**（2026-10-01 改正）
  >
  > 本 Step 原来写的是 `git grep MUTM -- src/` —— **窄前缀**。而 §36.5 记着那次教训：
  > 我用 `"MUT0|MUTT|MUTM"` 去查，报"干净"，而工作树里**正挂着 `# MUTR02`**（一个反向 canary）。
  > **窄前缀漏掉的东西，正是"我以为查过了"的那一类** —— 那一次我差点据此把一个假红记成发现。
  >
  > **第 4 查是"读数时的那棵树"那条纪律的可执行形式**（§36 / §51）：
  > 工作树不干净时取到的任何读数，都可能描述的是**别人正在改的那个状态**。
  **用 `git merge --ff-only`**：它把"能不能快进"从假设变成执行时的断言
  （读数见 `reports/p11_multimodel_experiments.md` §10：分叉点就等于 `master` 尖端，
  即当前是一次纯粹的快进）。

---

## 完成标准

- [ ] 段表能同时承载四种段，**一次 `commit()` 一起换**
- [ ] 一个实体一个身份，**来自源数据**；边的身份是复合键不是行号
- [ ] **一次 `put()` 落三个投影**，中途 kill ⇒ 全在或全不在
- [ ] **I-MODEL 可校验**，并能指出是哪条实体缺哪个投影
- [ ] 自研关系执行器与图遍历**与 SQLite oracle 逐行相同**
- [ ] **规划器的选择真的改变执行**（不是只改变输出文字）
- [ ] **B+ 树有了真实调用方**（删掉索引文件，结果不变但变慢）
- [ ] 多模型查询在真数据上端到端跑通
- [ ] **`MultiModelStore` 有生产调用方**（`mm-hybrid`），且那条路上**没有 content-id 桥**
      （Task 15；**本轮的实测是 0 个调用方**，见 Task 15 开头那三条 `git grep`）
- [ ] 旧 `Engine` / `SegmentDirectory` 不再接新查询，线 4 路径原样保留（spec §4.5，
     按 Task 15 Step 3 的"加牌子、不删代码"执行）
- [ ] **提交点的成本按批摊薄**（spec §4.6）：`put_edge` 读映射表的次数**不随边数增长**、
      `put_many` 的 N 个实体**只换一次提交点**，而**一个实体及其全部投影仍是原子单元**
      （Task 17。**本轮补这条之前的实测是 `O(E×N)` + 提交点被替换 11525 次**（= 实体 7410 + 边 4115；见 G119 现象六与 Task 17 的「改之前」读数）——
      这条标准与承接它的 Task 都是本轮补的：**spec 里写全了裁定，却没人被派去做**）
- [ ] **`mm-hybrid` 查得动任何维度的库**：`--embedding hash` 按**库记录的 `vector_dim`** 建
      （**128 维与 512 维的库都要有用例**——只测一个的话，"把 `HASH_DIM` 改成那个数"的实现照样过），
      `--embedding bge` 维度不符时报错并**说清两个数**（Task 18。**本轮补这条之前**：
      真库那条命令是红的，`查询向量有 512 维，而这个库的向量空间是 128 维`）
      > **实测（Task 18 交付时）**：真库那条命令退出码 0（`m = 214` / `n_live = 3720` /
      > `m* = 602` / `relational_first`）；两个维度各一条参数化用例；变异测量 **7 杀 / 7**，
      > 其中"恒按 `HASH_DIM` 建"**只被 128 维那条**杀、"维度读成常量 128"**只被 512 维那条**杀
      > （`scripts/mutation_line5_task18_dim.py`；读数见 `reports/p11_multimodel_experiments.md` §40）。
- [ ] `python -m pytest -q` 全绿，既有 1,529 条**一条不删不放宽**
- [ ] **没有文本的实体不该有向量行；零向量在排序路径上跳过、查询向量自己是零向量时报错**（Task 19）：
      空文本实体 ⇒ 没有向量行且 `verify()` 不报缺口；含零向量的库上**三条顺序都跑得通、
      且三条的结果逐条相同**、那条实体不出现在结果里；`_cosine` 被直接调用与
      "查询向量自己是零向量"**仍然报错**
      （⚠️ 这一条的表述**改正过两次**——见 Task 19 Step 4 与 spec §6.2：**"点名"是我编的词**，
      `_cosine` 只有两个调用者、两条都是排序路径）
      **⚠️ 口径（2026-10-01 补，G123 现象十）**：以上都在**一次装载**之内成立——
      `put_row` **不碰向量投影**，所以"文本原来有、这次空了"的**二次装载**会**留下那一条旧向量**
      （装两次同一份数据不受影响，幂等那条既有用例钉着）。要让"清空文本"真的下掉向量行，
      得动向量段，**那是另一个 Task 的面**（本 Task 的改动面被划在装载路径 / `verify()` 的逐实体判定 /
      两条排序路径上）。**夹具里"文本从有到空"这一格今天没有用例**，因为要造它得先有一份"改过的原始数据"。
- [ ] **装载完成的库盘上有两张派生邻接**（Task 20）：与边段逐条相符，
      且未封存的库仍然能加边（`seal_graph` 从"零调用方"变成"装载路径调它"）

---


## 明确不做（spec §10）

并发与隔离级别、WAL/ARIES、量化、grouping search、分区裁剪、完整 SQL 前端、
页级缓冲池替换、图的高阶算法、向量模型的重写。

**但提交语义只有一处定义**——那是并发以后的落点。

---

## 实施中发现的问题（执行本计划时，凡发现计划本身有缺陷，一律追加到本节）

> 格式与线 3/4 相同：**现象 + 实测 + 裁定 + 对后续 Task 的推论**。
> 改动必须与执行它的那次提交一起进来（可以单独一次 `docs(plan):` 提交）。
> 编号接着线 3 继续用 **G**（线 3 到 G102，线 4 用 F1–F24）。

**G103 —— Task 1 的测试片段调了三个不存在的接口，而其中 `commit(seal=True)` 是"不可能实现"的那一个。**

**现象**：计划的 Task 1（Step 1/Step 3）这样用段表：

```python
d = SegmentDirectory.create(tmp_path, first_doc_id=0, kinds=("vector", "row"))
d.commit(seal=True)                                        # ①
d.add_segment(kind="nosuchkind", name="seg-0001", rows=0)  # ②
assert kinds_in(again) == {...}                            # ③ 读的是 directory.segments
```

三处都跟线 3 的真实接口对不上，而且**不是笔误**：

1. **`commit(seal=True)` 不可能存在。** 封存要写下"这一段有几行"，而行数是
   `SegmentStore` 从段文件大小算出来的，**段表里从不存行数**（线 3 的裁定：多一个
   "声称的行数"就多一个可能与事实不符的数字）。目录不知道行数，就算不出后继段的
   `first_doc_id`；而校验要求同类型的 `first_doc_id` 严格递增，所以"封存完追加一个
   起点不变的空段"会被自己的校验当场拒掉。**这条接口不是没实现，是实现不出来。**
   用例改成走真实提交路径 `commit(refs)`。
2. **`add_segment(kind=..., name=..., rows=...)` 是凭空的**：`rows` 不进段表（同上），
   而"往段表里加一段"在线 3 里只有一条路——`commit()` 换整张表。为了不发明第二套
   写入口，"没注册的 kind 当场报"改钉在**真实入口**上：`create(kinds=…)`、
   `SegmentRef(kind=…)`、`suffix_of()`（三处过同一个 `coerce`）。
3. **`directory.segments` 不存在**：`SegmentDirectory` 对外是 `refs`（带行数的
   `segments()` 是 `SegmentStore` 的方法，不是段表的）。`kinds_in()` 改读 `refs`。

**计划没写、但一写就撞上的裁定**：`create(kinds=("vector","row"))` 与线 3 那两条区间
规则**互相矛盾**——"`first_doc_id` 严格递增"与"只有最后一段可以是 growing"原本是
**按整张表**查的，而两种类型的第一段都该从 0 起、每一类都该有自己的 growing 末段
（两类共用一个"最后一段"根本无从谈起）。**裁定：每个 kind 有自己的 doc_id 空间，
这两条规则按 kind 各查一遍。** 单 kind 的段表（含 `data/` 里全部线 3 的库）上，这两条
与从前**一字不差**——既有用例第三条照旧红/绿（`test_segments.py` 的"严格递增"
两条、"只有最后一段可以是 growing"一条，本次改动后 149 条段相关用例全绿）。

**推论给 Task 4/5**：多类型段表里 `owner_of` / `span_of` / `growing` 都必须挑明是哪
一类，跨类型混着答会给出一个**看不出错的**错答案（删除路径拿它去找墓碑，落到错的段上
就永远过滤不掉）。已加 `owner_of(doc_id, kind=…)` 与 `growing_of(kind)`；`growing`
保持线 3 语义（= 向量段），`span_of(ref)` 改按 `ref.kind` 找下一段。

**另一条有意思的实测**：`kind` 存字符串还是存 `(str, Enum)` 成员，在 Python 3.11.0 上
**观测不到任何差别**（`hash(SegmentKind.VECTOR) == hash("vector")`、`==` 也成立，
JSON 序列化同样是 `"vector"`），所以那条变异体杀不掉——它是**等价变异**，不是用例写得
松。报告里如实列了它。

**证据**：`tests/test_segment_kind.py` 12 条（含两条**独立夹具**的向后兼容用例：
手写 JSON + 真库里逐行删掉 `kind` 行）；`scripts/mutation_line5_task1_segment_kind.py`
（11 条变异 + 2 条反向 canary，先证变异真的被加载）。

---

**G104 —— Task 2 的样例代码会把同一个实体变成两个身份（三处都不报错），而计划给的变异表还配错了一条用例。**

**现象**：计划的 Task 2（Step 1/Step 2）这样归一一个 id：

```python
# ① 按"值的形状"定 id 空间
if isinstance(src_id, str) and src_id.isdigit():
    return EntityKey(k.value, int(src_id))          # 全数字的 32 位 hex 用户 id → int
# ② __post_init__ 只校验复合键，不归一
if (k in _COMPOSITE) != isinstance(self.src_id, tuple):
    raise ValueError(...)
# ③ 复合分支直接拆
if k in _COMPOSITE:
    pair = tuple(src_id)                            # "ab" → ('a','b')
```

三处**都不会报错**，而且都指向同一件事：**身份不是 `(kind, id)` 的函数**。

**实测（`data/relational.db`，只取 id 与计数）**：

| 事实 | 读数 |
|---|---|
| 赞同数最高的那条回答的 id | `2077887321098265864`（SQLite `typeof` = `integer`，19 位） |
| 它在 float 里落回来 | `int(float(id))` 差 **8**（`2.0778873210982659e+18`） |
| `users.user_id` 的形状 | 3690 条**全是** 32 位 hex（`user_id GLOB '*[^0-9a-f]*'` 命中 0 条） |
| 源数据的关系模式 | `users.user_id` 是 `CHAR(32)`，其余主键是 `BIGINT`（schema 决定 1，原话："**不要为了『好看』统一成一种**"） |

**裁定一：id 空间按 kind 声明，不按值的形状推断。** 按形状定的后果是一条**静默**的错：
`"0"*32` 是合法的 `CHAR(32)` 值，它会变成整数 `0`——同一个实体从此有两个身份（`"0"*32`
与 `0`），而两边都不报错。现在：数字型 kind 一律 `int`、hex 型 kind 一律 `str`，类型不对
**当场报错**（`True` 也拦：`isinstance(True, int)` 为真）。**并且不写 `try: int(src_id)`**
——`int()` 会笑纳 `"1_000"` / `"+1000"` / `" 1000"` / 全角 `"１２３"`，它们都不是源数据里
的 id。`float` 更要挡在门外：它进来就说明这个 id 已经被加工过了。

**实现上落成一张注册表**（`_ID_SPACE`：`user → hex`、其余 → `bigint`、`follow →
composite`），经 `_space_of()` 查；**漏声明一个 kind 或写错空间名都当场报错，不兜底成
数字型**——"漏了就当数字处理"正是上面那条缺陷的翻版（以后加 kind 时最容易踩）。注册表
本身有直接用例（键集合必须与 `EntityKey.KIND` 逐字相同、每格的值必须与源数据的类型一致），
两处漂移用 `monkeypatch` 造出来各钉一条。

**裁定二：`__post_init__` 与 `normalize()` 走同一条归一路径。** 计划那样"只校验不归一"
的后果是 `EntityKey("answer","1000") != EntityKey("answer",1000)`（hash 也不同）：同一张
关系表里会同时存在两条"同一个实体"的行，而按主键查只命中其中一条——**这正是"一套身份"
这句话要防的东西**。身份是 `(kind, id)` 的函数，与从哪个入口进来无关。

**裁定三：复合键只接受恰好两个元素的 `tuple`/`list`。** 字符串是序列，计划的
`tuple(src_id)` 让 `normalize("follow","ab")` **静默**得到 `('a','b')`（凭空造出一条边，
而它还能被写进段里、还能被查）；整数则抛 `TypeError`（不是"当场报错"）。集合/字典/生成器
也一律拒——`{A,B} == {B,A}`，没有方向，而 `(A→B)` 与 `(B→A)` 是两条边。两个端点各自还要
过一遍 user 的 id 空间，所以**行号根本构造不出来**："边不是行号"因此有了可观测的形式。

**计划没写、必须补的一条**：**hex 原样保留，不转小写**。真数据里 3690 个 `user_id` 全是
小写，所以这条在真数据上**观测不到差别**——那就取更简单的那条（一个字节都不动），不引入
一处看不见的加工。

**计划给的变异表配错了一条用例**：Task 2 Step 4 把"复合键排序前先 `set()`（丢掉方向）"
挂在 `test_two_different_edges_are_not_equal` 上，但那条用例是**直接构造 `EntityKey`** 的
——归一化那处代码根本没被调用，变异杀不掉。用例改成走 `normalize()`，并另加一条
"字符串不会被拆成两个端点"。

**推论给 Task 5（记录，未改那一节正文）**：`scan_index` 里
`out.append((self._key_of(kind, k[1]), …))` 的 `k[1]` 是**被扫的那一列的值**（`put_row`
写进去的键是 `_idx_key(values[column], key) = (key.kind, str(值))`），**不是实体的
`src_id`**。于是计划自己的用例
`assert sorted(got) == [1005…1011]` 拿不到实体 id（会拿到赞数 `[50…110]`）——两者对不上，
按那一节的代码写必红。修法：索引键里带上 `src_id`（例如
`(kind, str(值), str(key.src_id))`），再按它拼回 `EntityKey`。顺带：`_key_of` 那种
"从字符串反推 id"的写法遇到文本列会直接撞上 `identity` 的 id 空间校验——那正好把这个缺陷
从"静默返回错的 id"变成"当场报错"。

**证据**：`tests/test_identity.py` **19 条**（每条先量"这个值为什么能区分对错"，例如
`int(float(id)) != id`；含一条把 Task 3/5/8 的用法逐字复刻的接口契约用例）；
`scripts/mutation_line5_task2_identity.py` **22 条变异 + 2 条反向 canary**，先用
`inspect.getsource` + `sentidb.__file__` 证明变异真的被加载，实测 **22/22 杀死**、
2 条反向 canary 存活（存活那两条按规矩跑了全量：`1560 passed, 1 deselected`；全量复核带
"还原后基线复核"，见上表下面的说明）。

---

**G106 —— Task 4 的两条截断用例"跑不起来"（异常在构造函数里，不在 `read` 里），样例的第五次撞上 G103 那三个不存在的接口，变异表第 4 条还把"拒绝"错写成"静默截断"。**

> 编号说明：主控把 **G105** 留给了收尾中的 Task 3，所以本条是 **G106**（G105 暂为空位，
> 由 Task 3 的条目补上）；G106 之前的编号到 G104 为止。

**现象**：计划的 Task 4（Step 1/Step 2）这样测截断：

```python
p.write_bytes(raw[:-3])          # 砍掉最后一行的尾巴
seg2 = RowSegment(p)             # ① 构造写在 raises 块**外**
with pytest.raises(ValueError, match="第 5 行"):
    seg2.read(4)                 # ② 以为异常从这里出来
```

而 Step 2 的实现里，**截断是在 `_scan()` 里发现的**——`_scan` 在 `__init__` 里跑，
所以异常来自①，`pytest.raises` 看到的是"用例自己 error 了"。**两条截断用例
（`test_a_truncated_tail…` 与 `test_the_declared_length_must_match_the_payload`）
按原文写必红**，而报错信息（"ValueError: 行段的第 5 行被截断了…"）看起来像是
"这个断言真的在测别的东西"。第三处是 G103 的老毛病：`d.add_segment(kind=…, rows=…)`、
`d.commit(seal=True)`、`directory.segments` 三个接口都不存在，段名 `rel-0001`
也不是合法段名（段名规则是 `seg-NNNN`，`segment_index()` 这一次会报错，纯属运气好）。

**实测（本机，Task 4 落地后的读数）**：`tests/test_row_segment.py` **18 条全绿**；
`scripts/mutation_line5_task4_row_segment.py` **16 条变异 + 2 条反向 canary**，
16/16 杀死、2 条 canary 存活（先证变异真的被加载：`inspect.getsource` 标记 +
`sentidb.__file__` 指向工作区 `src/`）。

**裁定一：截断与"前缀越界"一律在打开时（`_scan`）拒，不留半个可用的段。**
理由是行段与向量段最要命的那处不对称：向量段有"文件大小必须是 `dim*4` 的整数倍"
这个廉价判据，而**行段的任何字节数都可以是若干行**——所以完整性只能靠逐行校验
前缀得到。放它进内存的后果不是"读到半个 JSON"，而是**后面每一行的边界都错位**，
而错位的行看起来像合法数据（`read` 返回一段对得上的字节，`json.loads` 能过）。

**裁定二：两条校验都留，因为它们看的是两个时刻的两件事。**
`_scan` 挡"打开时文件就短了"；`read` 再挡一次"打开之后文件被外部截断"以及
"前缀与实际载荷不符"。计划只写了前者（且写错了位置），把后者当成同一件事。
实测：只留 `_scan` 那一处时，`reader.read(1)` 会返回一段**半截载荷**
（`test_reading_after_an_external_truncation_refuses_the_short_payload` 就是钉它的，
变异 R02 在这里被杀）。

**裁定三：`MAX_PAYLOAD` 的功能是"拒绝"，不是"检测"——所以计划那条变异说明是错的。**
计划写"若上限被去掉，超长写会**静默截断**"。实测与推导都否掉它：
`struct.pack("<I", 2**32)` 当场 `struct.error`（不是静默），而去掉上限之后
截断/错位照样被 `_scan` 的边界检查抓住，**只是错误信息换了一句**。
所以上限的实测作用是两条：`append` 对超限载荷**直接报错、绝不截断**（变异 R05
把"先写前缀再报错"改成"先写前缀"，盘上就留下 4 字节半截行——那条用例断的是
"文件一个字节都没变"）；以及给出"文件很可能损坏了"这句指向对方向的话。
**（这一条是推导，没有单独跑变异体；跑过的是 R04：把前缀从 u32 改成 u16，
64KB 的行当场切坏，被极值用例杀死。）**

**裁定四（关键，写进模块 docstring）：`[u32 长度][载荷]` 这个格式挡不住"把前缀改小"。**
没有校验和时，被改小的前缀会让切行错位，而错位处若恰好读出一个**很小的数**，
就会切出一串"长度对得上、内容却是错位的"行，本模块无法察觉（错位处读出大数时
才被边界检查抓住）。要挡住它必须给每行加校验和，而那会改格式（`segment_kind`
钉的就是 `[u32 长度][payload]`）。**这条不等同于缺陷被藏起来**：它写在模块
docstring 的"已知挡不住的一类损坏"里，留给"关系段要不要校验和"的后续裁定。

**推论给 Task 5（必须遵守）**：

1. 关系段的**路径一律从 `SegmentDirectory.paths_of(name)` 取**：它返回
   `(主文件, *派生结构, 墓碑)`，关系段是 `("<name>.rows", "<name>.del")`
   ——**没有**向量段那样的 `.ids`；手拼路径会拼出 `seg-0009.seg` 这种谁都读不到的名字。
2. **墓碑目前只在进程内有效**（`_tombstones` 是内存集合）：重开之后被删的行会回来，
   这是 `test_a_tombstone_does_not_survive_reopening_yet` 钉住的**边界**。
   把 `.del` 接上来时，那条用例要**主动改红**（它同时是"墓碑持久化"的验收位）。
3. **半截行的恢复入口还没有**：`_scan` 拒绝打开一个尾部半截的段，而装载路径
   需要一个"砍掉最后一行"的动作（向量段那边是 `truncate(count)`，行段给不出
   `count`，只能给字节偏移）。这条留给段装载路径，不要在 `RowSegment` 里加
   `repair=True` 之类的隐式修复——静默修复与静默损坏长得一模一样。

**证据**：`tests/test_row_segment.py` 18 条（极值 0B/1B/64KB/16MB、截断报行号、
前缀越界、只剩前缀、打开后截断、墓碑不挪行、行号类型与越界、失败追加不留半截行、
超限拒绝不截断、create 不清空、缺文件不静默新建、重开重建偏移表、生命周期、
与向量段共用一次提交）；`scripts/mutation_line5_task4_row_segment.py`（16 变异 +
2 反向 canary）。

---

**G105 —— Task 3 的样例代码有六处跑不起来（两处会静默给出错答案），变异表里还有两行配错了用例，其中一行是"那条断言本身是空转"。**

**现象**：把计划 Task 3 Step 1/Step 2 的两段代码原样抽出来（只把 import 的模块名换成本地
文件），跑**计划自己那 7 条用例**：实测 **6 failed / 1 passed**。6 条里有 5 条根本走不到
断言上——第 4 次插入之后再读就当场 `TypeError: '<' not supported between instances of
'tuple' and 'str'`。**这不是笔误，是页面格式本身写不成**。

**逐条裁定**（六处，前两处是"静默错"，其余是崩或漏校验）：

1. **键的编解码写不成。** 页面格式写的是 `keys n × [u16 长度][utf-8 字节]`，
   `_encode_keys` 对非字符串键做 `str(k)`——而这里的键是**字符串元组**
   （`EntityKey.as_tuple()` 的产物）。`str(("answer","1"))` 落盘是 `('answer', '1')`，
   读回来是个**字符串**；重开之后 `get(("answer","1"))` 拿元组去 `bisect` 一串字符串，
   当场 `TypeError`。**裁定：键按 JSON 数组编码、解码回元组**（与 Python 的元组序一致，
   因为盘上的字节只是容器，比较是在内存里的元组之间做的）。
2. **"一页里同一个 key 只会出现一次"是假的。** 页面格式写的是 `leaf n × [u64 value]`
   （值数 = 键数），`_regroup()` 的 docstring 直接声称"重复值挂在同一个 key 下，
   所以铺平之后逐项对应即可"。**重复值是常态**（`voteup_count = 0` 实测 368 条）：
   一个键挂 20 个值时，读回来变成 20 个"只有一个值的键"。**归因实测**：只把第 1 条修好，
   就 6 passed / 1 failed，剩下那一条正是这个——`assert [0] == [0, 1, …, 19]`。
   **裁定：每页带一个逐键值数 `counts`（n × u16），读回时按它分组；`n_vals` 与
   `sum(counts)` 不符当场报错**（那是坏页）。
3. **"先写页、再分裂"会让超载的页真的落盘。** `_put` 在插入后先
   `self._write_page(page)`，再看 `len(keys) > order` 决定分裂。于是 `order+1` 个键的页
   会写一次——键长一点（Task 5 的索引键 ~35 字节）就撞上"页面溢出"，而这一页本来马上
   就要被拆掉。**裁定：先改内存里的结点，超了就分裂（两半各写一次），否则写这一页。**
4. **`delete()` 声称返回 bool，却对"键在、值不在"抛 `ValueError`**（`list.remove` 的行为）。
   删一条不存在的数据是索引重建、重复导入这类批量路径的常态。**裁定：如实
   `return False`。**
5. **`_find` 里那处故意留的反面样本**（`value_ok(page, i)` + 三元表达式）照抄进来就是
   "一段谁都不需要、却看起来在做事的分支"（spec §1.2 要根治的病）。计划已注明要删，
   **实施时删掉了**。
6. **`__init__` 的"文件在不在"判据错**（计划没写、但照抄会静默毁数据）：
   `exists = … and getsize >= 头大小`，`if create or not exists: open(path, "w+b")`——
   一个被**截到不足 32 字节**的索引文件走了"新建"那条路：不报错，还**把剩下的字节抹掉**。
   而且 `create=False` 遇到不存在的文件会静默建一棵空树，"拼错的索引路径"于是表现成
   "索引里就是没有这条数据"。**裁定：不存在 ⇒ `FileNotFoundError`；存在但读不出头、
   或页数与文件长度不自洽 ⇒ 报错。**

**计划没写、但落盘这一层必须有的两处**：**缩根**（根只剩一个孩子要降层、根空了把
`root_page_id` 归 0——不写它功能也对，但"空树 = 页号 0"这条约定破了，叶子占用率的下界
断言也会被"根底下孤零零一片叶子"搅乱）；**孤儿页不回收但页数照算**（合并/缩根留下的页
不再可达，交给 compaction——与行段的墓碑同理；**页数照算**，否则"页数 vs 文件长度"的
自洽校验会在重开时把一棵好树判成半截的）。

**变异表配错的两行（这次是"配了一条杀不动的用例"）**：

| 计划写的 | 实测 |
|---|---|
| `test_a_split_writes_the_parent_back`（**6 个键**）杀"分裂后不写回父结点" | **杀不掉**。6 个键触发的是**根**叶子的分裂，新根由 `put()` 自己显式写出，`_put()` 里那句写回父结点根本没被执行到。单独探过：把变异体应用到本实现上，那条 6 键用例 **PASSED**，而插 60 键（并先断言树高 ≥ 3 证明"非根叶子真的分裂过"）的那条 **FAILED** |
| `test_a_split_writes_the_parent_back`… 之外，`test_a_root_split_changes_the_root_page_id_in_the_header` 杀"根分裂后不更新文件头" | **杀不掉**：它插到 60 个键，而那之后还有很多次页分配，`_alloc()` 每次都会顺手把文件头写对——**漏掉的那次写头被后来的分配掩盖了**。补了一条"插到**恰好**根分裂为止、之后不再分配页"的用例才杀掉 |
| `test_it_agrees_with_the_in_memory_tree` 里 `assert disk.range(lo, hi) == mem.range(lo, hi)` | **这条断言本身是空转**：端点是 `("answer","50")` 与 `("answer","150")`，而 `as_tuple()` 用的是**字典序**——`"50" > "150"`（'5' > '1'），于是 `[low, high)` 是**空区间**，两个空列表当然相等。一个"`range` 恒返回空"的实现照样绿（实测 B28 在计划那条用例下 PASSED）。样例已换成真的有序的端点，并先断言"结果不是空的" |

**"一条错误实现也能满足的断言"在这里出现了三次**（6 键用例、根分裂那条、空区间那条），
都是同一类：**断言看起来在测一件事，实际测的是"两边都空/都没变化"**。

**另一条实测**：把"叶子合并后不修 `next_page`"的变异体写成**只删一行**（不带标记）时，
金丝雀当场报 `MUTANT NOT LOADED`——**变异脚本的"真的被加载"这道闸是有用的**，
不是仪式。补齐标记后它正常被杀。

**推论给 Task 5/8**：
1. `BTreeFile` 的键是**字符串元组**、值必须是 u64 整数（索引里存 row_id）；
   `range` 是**半开区间**，端点必须与 `EntityKey.as_tuple()` 同一个序——Task 5 的
   `_sort_key` 已经这么写了，但**端点反了不会报错，只会静默少行**（上面第三条就是现场）。
2. **一个键的值不能多到一页装不下**（本层不做"重复值溢出页"）。Task 5 的索引键要带
   `src_id`（G104 的修法），那样每个键下的值很少；若以后要在低基数列
   （如 `is_answered`）上建索引，得先做溢出页。

**证据**：`tests/test_btree_file.py` **30 条**；`scripts/mutation_line5_task3_btree_file.py`
**28 条变异 + 2 条反向 canary**，实测 **28/28 杀死**、2 条 canary 存活（存活那两条按规矩
跑了全量：`1608 passed, 1 deselected`；每条变异先用 `inspect.getsource` + `sentidb.__file__`
证明真的被加载，目标用例没杀的会再跑全量并做**还原后基线复核**）；三个一次性证据脚本
（原样抽计划样例跑它自己的用例 / 单处修复归因 / 6 键对照探针）放在工作区的 `_scratch/`
下，不入库——它们的读数都写进了上面几张表。

---

**G107 —— Task 5 的样例代码有八处缺陷：两处**静默给出错答案**（索引键的身份、字典序当数值序）、**一处让计划自己的判据恒真**、**一处让计划自己的夹具第一行就红**。**

**现象**：计划的 Task 5（Step 1/Step 2）这样写索引与范围：

```python
def _idx_key(value, key): return (key.kind, _sort_key(value))       # ① 键里没有 src_id
for k, row_id in idx.range(...):
    out.append((self._key_of(kind, k[1]), self._row_at(kind, row_id)))   # ② 用"列值"反推实体
def _sort_key(value): return str(value)                             # ③ 字典序
def __init__(self, path):
    self._load()                                                    # ④ 缺 schema.json 就抛
def put_row(self, key, values):
    for column in self._schema[key.kind]:                           # ⑤ 有值就建索引
        if column in values and values[column] is not None: ...
assert rows_after > 7                                               # ⑥ 判据的界是常数
```

**① + ② 是同一个缺陷的两半（G104 推论已经算出来，实施时被实测证实）**：`k[1]` 是"被扫的
那一列的值"。扫数值列时它**不报错**——`EntityKey("answer", "50")` 对 bigint 型 kind 是合法
的，于是 `scan_index` **静默**把赞同数当回答 id 返回。实测：变异体 M01（`index_key[2]` →
`index_key[1]`）与 M05（键只留两段）分别被 `test_a_secondary_index_answers_a_range` 与
`test_the_index_key_carries_the_entity_id_not_the_column_value` 杀死。**裁定：键是
`(kind, 值的保序形式, src_id)`，第三段必须可逆**——`_sort_key` 那一段是保序编码
（实测 `1005 → "0041005"`），**拿它反推 id 会得到 41005**（我第一版就是这么写的，测试当场红）。

**③ 字典序不是数值序，而计划还说它"必须与 `EntityKey.as_tuple()` 用同一套规则"。**
那句话只对**身份**成立（身份只需要一个全序）；**列值的范围端点要比大小**。实测
（`_scratch/probe_task5_plan_defects.py`）：voteup `0,10,…,190` 上 `range(50, 120)` 在字典序下
命中 **0 条**（`"50" > "120"`，区间是空的），在本实现的编码下命中 **7 条**（50…110 →
回答 1005…1011）。**裁定：非负整数按"位数前缀 + 定长数字"编码**（实测
`0→"0010"`、`10→"00210"`、`50→"00250"`、`100→"003100"`、`110→"003110"`、`190→"003190"`，
字典序恰好是数值序），文本原样，**负数当场报错**（定宽补码没做，静默按字典序排就是这条错的
重演）。

**⑥ 那句判据的后半句挡不住它要挡的变异体——这是本节最要紧的一处。** 计划写
`assert rows_after > 7`，并在变异表里写"`scan_index` 改成全表扫 …**必须靠后半句**
（`rows_after > 7`）"。**实测**（把读路径的 `_index_if_present` 改成恒 `None`，即"从不查
索引"）：`rows_before`（累计）= 210、`rows_after`（第二次扫描的增量）= 20 ⇒ **`20 > 7` 成立**，
第一句"结果相同"也成立——**一个从不建索引的实现照样通过那条用例，而那正是它要挡的东西**。

更要紧的是：**我第一版把第二句改成 `rows_after > rows_before` 也是错的**——那是拿"第二次的
增量"和"累计总数"比，只是**数值巧合**（有索引时到那一刻累计恰好是 7，`20 > 7` 看着像
"变多了"）。实测那个"从不查索引"的实现上 `20 > 210` 为假：**它杀得掉这个变异体，但不是
因为它问对了问题**。**裁定：两次读数都要是同一种操作的增量**（`reads_full > reads_indexed`），
另外再立一条"有索引时**恰好**只取命中的那 7 行"（`test_the_index_scan_reads_only_the_rows_in_range`）。

**④ `_load()` 无条件放在 `__init__` 里，缺 schema.json 就 `FileNotFoundError`——而本节自己
的夹具是"先构造、再 `create()`"**，于是夹具第一行就红（变异 M18 实测：红在夹具上，报错信息
与断言毫无关系）。**裁定：没建库的空目录是合法的**（`MultiModelStore(path)` 不抛），需要
schema 的动作（`get_row` / `scan_index` / `rows_in` / `put_row`）**当场报错**，不是静默当成空库。

**⑤ 见 G108**（"有值就建索引"会撑爆结点页）。

**计划没写、但一写就撞上的三处**（都在这一节一次说清）：

1. **`create()` 不能在已有库上重写 schema**：那会静默换掉整张表的列定义，而行段里躺着的
   还是旧列的行——不一致只在读某一列时才现形（变异 M19）。
2. **同一个身份写第二遍是"换掉"**（下掉旧行的索引项 + 记墓碑），不是"再插一条"：再插一条
   的话按主键查会拿到**旧的那条**（索引里旧行排在前），"改过了"看起来没生效——一个静默的
   错答案。**并且"下掉旧索引项"这件事本身要有读数**：指向墓碑行的旧条目，读路径只会跳过它
   （结果不变、取数次数也不变），**它永远不会被回收——每换一行索引就永久长一条**。
   `index_entries()` 是它唯一的可观测形式（变异 M07 第一轮就是从这里逃逸的）。
3. **范围端点反了要当场报错**（G105 推论 1 的现场：反了不报错，只静默给一个空区间）；
   **端点类型不一致**（int 与 str）也要报错——"一个 int 与一个 str 之间没有有意义的区间"。

**另一条实测（"夹具巧合"那一类）**：变异 M20"值为 0 时不进索引"**第一轮逃逸**——因为建索引
时会先补老行的 `_fill_index` 用的是正确的 `is None`，把 `put_row` 那处的真假判断**顺手补上了**：
夹具第 0 条（voteup=0）是在索引文件还不存在时写的，于是它被后一次建索引补进去。补了一笔
"**后插的 0**"（索引文件已在时才写 0）之后才杀掉。

**推论给 Task 6/8/9**：

1. 索引键的**第三段要用可逆形式**（`str(src_id)`）；范围端点必须与写入时**同一套编码**；
   顺序不对时**报错**，不要静默空区间。
2. **每次 put 都要下掉同一个身份的旧行及其索引项，并记墓碑**——装载器（Task 8）会反复
   put 同一个身份（重跑、补数据）。墓碑持久化（`.del`）落地后
   `test_a_replaced_row_can_come_back_after_reopening_until_the_del_file_lands` 要**主动改红**。
3. 新增索引列之前先算 `max_key_bytes(order)` 的账（G108）。

**证据**：`tests/test_relational_engine.py` **28 条**；
`scripts/mutation_line5_task5_multimodel.py` **25 条变异 + 2 条反向 canary**，
实测 **25/25 杀死、2 条反向 canary 存活**（先证变异真的被加载：`inspect.getsource` 标记 +
`sentidb.__file__` 指向工作区 `src/`；没被目标用例杀的那条会再跑全量并做**还原后基线复核**）；
两个一次性证据脚本（"那句判据是不是恒真" / "字典序与索引键的字节账"）在 `_scratch/` 下，
不入库——读数都写进了上面几段。

---

**G108 —— 计划让"每一个有值的列"都进索引，而 B+ 树一页装不下长键；`order` 也不能照 `btree_file` 的默认 64（真数据里最长的索引键 68 字节 > 上限 51 字节）。**

**现象**：`put_row` 的循环是"schema 里有这个列、值不为 None 就建索引"，计划既没写索引集合
由谁定，也没写一个键能有多长。而 `BTreeFile` 的**键有上限**：一页 4096 字节。

**实测（字节账）**：

| 事实 | 读数 |
|---|---|
| 一页能装的键长 | `max_key_bytes(order) = (4096 − 17 − order×12) // order`；`order=32` → **115** 字节、`order=64` → **51** 字节、`order=128` → 20 字节 |
| 真数据里最长的索引键 | **68 字节**（`["user","0191…","<32 位 hex 的 user_id>"]`；`answers.author_id` 那条 67 字节）——**`order=64` 时上限只有 51，真实的 author_id 索引一条都写不进去** |
| 正文实测最长 | 38,087 字 ≈ **114,261 字节** utf-8 = 整页的 27.9 倍：拿它当键不是"慢"，是**页面溢出** |
| 计划原文的键 | 两段（`(kind, str(值))`）；G107 修好之后变成三段，更长 |

**裁定**：

1. **索引集合显式声明**（`DEFAULT_INDEXES`）：只声明计数、外键、时间戳这类短值列，**长文本列
   不声明**。没声明的列照样能 `scan_index`——**退回全表扫**，结果一样、取数动作多（这条有
   直接用例：`test_a_column_without_an_index_still_answers_correctly` 同时钉住"没建索引文件"
   与"取数动作 = 总行数"）。
2. **`INDEX_ORDER = 32`**，上限由页格式**推导**（`max_key_bytes`）而不是抄一个默认值；写键
   之前先算字节，超了**先于写盘**拒绝（不是写到一半撞上"页溢出"——那时半条已经落段，变异
   M16 实测就是"行被写下去了"）。
3. 页头的 17 字节在 `multimodel` 里重抄了一遍（不去 import `btree_file` 的私有名），并有一条
   用例把它与**真实页头**钉在一起——页格式改了会红，不会静默算错。

**推论给 Task 6/8**：

1. 图段/CSR 那边要用 B+ 树时先算同一个账；**低基数列**（如 `is_answered`）仍然不该用现在这棵
   树——那需要"重复值溢出页"（Task 3 已记）。
2. 装载器要**按 `DEFAULT_INDEXES` 的声明建库**，不要"有值就建"。

**证据**：`tests/test_relational_engine.py::test_the_index_key_limit_is_derived_from_the_real_page_format`
（把 `MAX_INDEX_KEY`、`max_key_bytes`、真实页头、以及"真数据里最长的键 > `max_key_bytes(64)`"
四处钉在一起）与 `test_an_index_key_as_long_as_the_schema_allows_still_round_trips`
（200 行、32 位 hex 作者 + 19 位 id 的键，写读 + 重开复核）；变异 M21（`INDEX_ORDER = 64`）
被这两条一起杀死。

---

**G109 —— Task 6 的样例：判据 3 对"从不碰 CSR"的实现恒真（实测计划那 5 条全绿）；CSR 存的是邻居值而不是 spec 定的边号（计划配的那行变异因此杀不掉）；另外三处照抄会静默做错事。**

**现象一（最重：判据本身恒真）**：计划的判据 3 只有一句"删掉 CSR 文件、从边段重建、逐条相同"。
它挡不住一个**从不建也不读 CSR**的实现——查询每次扫边段时答案照样对，
`drop_csr_for_test()` 与 `rebuild_csr()` 都可以是空操作。

**实测**（一次性证据脚本 `_scratch/prove_plan_task6_weak.py` + `_scratch/plan_task6_original_tests.py`：
把计划 Step 1 那 5 条用例**逐字**抽出来，跑在一个"查询恒扫边段 + `rebuild_csr`/`drop_csr_for_test`
都是空操作"的实现上）：

| | 读数 |
|---|---|
| 计划那 5 条 | **`5 passed`**（判据对"从不读 CSR"恒真） |
| 本 Task 的用例 | **`11 failed, 49 passed`**（那一轮之后又把计划那条"删了再建、答案相同"补了一句"重建确实把两份写回盘上"，于是它也咬了人：`10 → 11`） |

**裁定一：判据 3 必须是三句**（缺任何一句都会漏掉一类实现）：

1. 答案逐条不变（CSR 是派生的，不是事实来源）；
2. **取数动作变多**（`edge_reads` / `csr_fallbacks`：有 CSR 时只读"命中的那几条"，没有时读全部）；
3. **读路径不留新文件**（`has_csr` 仍为假）——少了这一句，一个"缺 CSR 时顺手重建"的实现会让第 2 句也变成恒真；

另加一条正面判据：**封存时确实写了两份、查询确实读了它们**（`has_csr` + `csr_lookups`
+ `edge_reads == 该节点的度数`）。计划原文还有半句"反过来写（CSR 里存边）会让重建结果与原来不同"
**也不成立**：CSR 里存边、边段也存边时，重建照样能建出一份一样的。

**现象二（存的东西与 spec 不一致）**：计划样例的 CSR 存**邻居 id**（`neighbors = [d for _, d in ordered]`），
而 spec §5.3 写的是"按 src/dst 排序的**边号** + 偏移数组"。差的不是风格：邻居 id 丢掉 `kind`，
两条只有 `kind` 不同的平行边在邻居值里长得一模一样。

而且**计划给这条配的变异杀不掉**：Step 3-5 表里那行"CSR 的 `offsets` 用 `sorted(set(...))` 丢掉重复邻居"
挂在 `test_the_csr_matches_the_edge_segment_row_by_row` 上，可那个夹具的邻居是 `[1,2] / [2] / [0]`
——**没有重复**，`set()` 前后逐字节相同（等价变异，与 G105 那两条空转断言同一类）。

**裁定二：按 spec 存边号**，于是"这一条目指向哪条边、什么 kind"可以逐条对拍
（`test_the_csr_matches_the_edge_segment_row_by_row` 直接解盘上的 `.out`/`.in` 与边段对）。
那行变异在新设计里连对象都不存在（同一个节点下的边号不可能重复——构造时就拒重复条目），
改写成"条目去重"的**等价变异 M46**，实测 SURVIVED，**如实列为等价变异**而不是"用例松"。

**现象三（静默吞边）**：计划样例的构造是"`neighbors` 装全部条目、`offsets` 只数声明过的节点"。
条目引用的节点不在 `node_ids` 里时（合并/迁移很容易造出来），那条边**留在数组里、offsets 数不到**，
于是从邻接里**静默**消失（边段里还在，谁都查不到）。**裁定三：构造时当场报错**（M31 杀）。

**现象四（计划没写、照抄会漏的五处）**：

1. **`add_edge` 的幂等**。真数据 `follows` 的主键就是 `(follower_id, followee_id)`——实测
   **4,115 条、0 条重复、0 条自环**，所以"同一条边写第二遍"是重复导入的常态；无条件追加会让边数涨
   （M01），而打开路径也会拒掉盘上的重复端点对（M07）。同一个端点对、不同 `kind` 则**当场报错**：
   一条边只有一个 kind，静默覆盖会让"这条边是什么关系"悄悄变成另一个意思。
2. **`edge_count` 从哪来**。计划只说了"它必须等于去重后的边数"。从内存集合数的实现，在盘上真写了
   两份（M02）时**照样报对**。裁定：**从文件大小算**（`st_size // 17`），并加一条"绕过对象往文件尾
   加一条记录"的用例（M03/M04/M05 都被它杀）。
3. **定长记录的截断判据**：大小必须是 17 的整数倍（与向量段"必须是 `dim×4` 的整数倍"同一条），
   截断时**报出第几条记录**。顺带记一笔——**这条是本 Task 自己先漏掉的**：`_scan` 的 docstring
   写了它、代码里没写，`test_a_truncated_tail_names_the_record_it_died_on` 当场红（M06 复现）。
4. **封存之后不许再加边**，且重开之后的判据是"**盘上有派生结构**"（`.out`/`.in` 任一存在，宁严不宽）：
   追加会让盘上的 CSR 悄悄过期，而那种不一致不报错、只让邻接少几条边（M27/M28/M29）。半份状态
   （崩在两次 `os.replace` 之间）另有直接用例：有的那份照用、缺的那份退回扫边段、但仍然不许追加
   （M26 杀"`has_csr` 用 `or`"的写法）。
5. **三个后缀只从 `segment_kind` 取一次**，且主文件必须叫 `<名字>.edges`：不校验的话，同一个边段
   在两处会派生出**不同**的 CSR 路径（`with_suffix` 拿最后一个点当后缀），表现成"另一处建的 CSR
   我没看见"（M10）。

**推论给 Task 7 / 8 / 9 / 14**：

1. **Task 7 不用改**（它只用 `out_neighbors` / `in_neighbors`），但要知道**返回顺序按边号、不是按
   邻居 id**——遍历里要按目标排序请自己 `sorted`。
2. **Task 8 的 `verify()`** 判"每条边恰好一条边记录"时，`edge_count`（文件）、`edge_records()`（文件）、
   两份 CSR 的条目数三者要一起对；本 Task 那条逐条对拍就是它的影子。
3. **Task 9 统一提交**接段表时，三份文件的路径已经只在一处拼（`GraphSegment.csr_paths_of`，与
   `SegmentDirectory.paths_of` 同用 `segment_kind` 的后缀）——别在装载路径再拼一次。
4. **一张没有归属的表（留给 Task 9/14）**：真数据里边的两个端点是 `CHAR(32)` 的 `user_id`，而
   spec §5.3 的边记录是 i64。**"`EntityKey` → 整数节点号"的映射表计划里没写谁负责**。本 Task 只做
   整数端点这一段，**不自己发明哈希**（哈希撞了就是两条边合成一条，而那种错查不出来）。
5. 计划 Task 6 的 `Files` 里没有变异脚本这一项，实际交了
   `scripts/mutation_line5_task6_graph_segment.py`（与 Task 1–5 一致）。

**证据**：`tests/test_graph_segment.py` **60 条**（判据 1/2/3 各有多条独立判据：反图互换、自环、
只当过终点/只当起点的节点、空图、半份派生结构、坏 CSR 文件、外部截断后的短读、19 位 id、
记录格式契约，以及 `CSR` 本体的 8 条直接用例）；`scripts/mutation_line5_task6_graph_segment.py`
**46 条变异 + 2 条反向 canary**，实测 **45 条杀、1 条等价变异（M46）存活**、**2 条反向 canary 存活**
（每条先用 `inspect.getsource` + `sentidb.__file__` 证明真的被加载；存活那些按规矩跑了全量
**1696 passed, 1 deselected**）。第一轮有一条 `CANARY-FAILED`：M31 的变异体只替换了 `raise` 的头两行、
剩下的 f-string 编不过——**"变异真的被加载"这道闸当场把它挡下来了**，与 G105 记的那次是同一件事。
两个一次性证据脚本在 `_scratch/` 下，不入库。

---

**G110 —— Task 7 的判据数错了量（真数据上差 82 个计数，而计划把它当验收读数）、`test_a_cycle_terminates` 对"去掉 visited"恒真、"遍历真的分层发生了"计划里没有任何判据；另外两处照抄会静默做错事。**

**现象一（最重：对拍两边数的不是同一个量）**：计划的 Step 1 用
`SELECT hop, COUNT(DISTINCT uid) FROM reach GROUP BY hop` 当逐跳真值，而 Step 2 的 `bfs` 数的是
"**第一次**到达的那一跳"。前者数的是"长度**恰好** k 步的终点"——`UNION` 按 `(uid, hop)` 去重，
所以**同一个节点可以在好几跳里各数一次**，环回到起点时起点也会再现；后者每个节点只出现一次。

**实测**（`_scratch/plan_task7_original.py`：把计划 Step 1 那 7 条用例**逐字**抽出来跑在
计划 Step 2 的实现上）：

| | 读数 |
|---|---|
| 计划那 7 条 | **`5 passed / 2 failed`**（红的两条都是计划自己的问题） |
| 小图（0→1,0→2,1→2,2→3,3→0）上计划原样的查询 | `{1: 2, 2: 2, 3: 2}` |
| 同一张图上的 `bfs` | `{1: 2, 2: 1, 3: 0}` |
| 真数据（`follows` 4,115 条边，起点 `c329b6c2…`，出度 40）计划原样的查询 | **1 跳 40 / 2 跳 1,143 / 3 跳 80（合计 1,263）** |
| 同一份库上的 `bfs`（每个 uid 取 `MIN(hop)`、排掉起点） | **1 跳 40 / 2 跳 1,141 / 3 跳 0（合计 1,181）** |

差在哪：第 2 跳那 1,143 个里有 **2 个是起点的直接关注对象**（第 1 跳已经数过），第 3 跳那 80 个
**全部在第 1/2 跳就到过了**——82 个重复计数。这正是计划自己写下的那句警告
"只对总数的话，第 2 跳多一个、第 3 跳少一个会互相抵消"：只不过它**在真数据上真的发生了**，
而计划把第一行那组数当成了验收读数（"逐跳必须是 40 / 1,143 / 80（已实测）"）。

**裁定一：`bfs` 数"最短距离分层"（`levels[k]` = 最短距离恰好 k 的节点，起点只在第 0 跳）。**
理由是它才是 Step 2 的代码与 docstring 说的那个量（`levels[hop] = nxt`，而 `nxt` 只装
`nb not in seen`），也是**唯一让 `seen` 成为承重墙**的量。对拍真值相应改成
`SELECT uid, MIN(hop) FROM reach WHERE uid <> ? GROUP BY uid`（起点必须显式排掉：CTE 的锚点
只装"一步能到的节点"，环回到起点时它会以 hop≥1 再现）。计划原样那条查询**留着**——
它现在专门用来证明这两个量不是一回事（`test_the_newly_reached_layers_are_not_the_exactly_k_step_nodes`
与真数据那条用例都把它钉住了）。

**现象二（判据本身恒真：遍历根本没发生也全绿）**：计划那 7 条里**没有一条**能看见
"先把全部可达扫一遍、再按层切分"这种实现——它的**层集合与真 BFS 逐条相同**。
实测（`_scratch/probe_task7_escapees.py`，把这个实现装上去再跑计划那 7 条）：
**`5 passed / 2 failed`，红的那两条与变异无关**（就是上面那两条本来就红的），
也就是说这个变异体**一个额外的杀都没有**。

**裁定二：把"碰了哪些节点、按什么顺序碰"变成读数。** 本 Task 用 `RecordingGraph`
（包一层邻接表、按顺序记下每次 `out_neighbors` 调用）钉四条：
`depth=1` 时**除起点一个节点都不许碰**；**孤立节点不许被碰**；**每个节点只许碰一次**；
碰的顺序必须一层一层（夹具的节点号与层序**故意不一致**：0→5→3→1，所以"按节点号扫一遍"
的实现会露马脚）。实测变异体 M08（预扫全部可达）被
`test_it_stops_at_the_depth_budget_instead_of_walking_the_whole_graph` 与
`test_the_walk_is_layered_and_only_touches_the_frontier` 杀死，而这两条是全仓库**唯一**能杀它的用例。
另加一条把遍历接在 `GraphSegment` 计数器上的判据：删掉 CSR 后答案不变、`edge_reads` 从 5 涨到 20。

**现象三（"去掉 visited 会挂死"是错的，那行变异配错了用例）**：`depth` 已经把循环界住了。
实测（`_scratch/probe_task7_escapees.py`：把"`seen` 不更新"的变异体装上去再跑计划那 7 条）：
**`test_a_cycle_terminates` 照样绿**——`set().union(*got.values())` 依旧等于 `{0,1,2,3}`，
只是第 3 跳从 0 个变成了 1 个。**计划那行"去掉 visited ⇒ 靠 `test_a_cycle_terminates` 杀"是错的。**
钉它的是"每个节点只属于一层"、"第 4 跳起必须为空"、"每个节点只被查一次"这三条。

**顺带一处（空转的分支）**：计划样例里 `if not nxt: 补上后面的空键 + break` 那几行是**空转的**——
删掉之后 `out_neighbors` 的调用序列与返回的键集合**逐字节相同**（空的 frontier 自己就把后面的键
补满了）。按 spec §1.2 的口径（G105 裁定 5 同一类）**删掉了**。留着的判据是"空跳之后不许再碰
任何节点"与"键必须补满"（少补键的变异体 M09 被它杀）。

**现象四（计划没写、照抄会漏的三处）**：

1. **那段 `if depth < 0: raise` 一条用例都没有**（计划 Step 1 里没有任何校验用例）——
   "没被调用的代码要有直接用例"。补齐：`depth` 的负数/`bool`/字符串/浮点各自当场报错，
   `None` 走"没有这个值"那条（规矩第 2 条），起点/终点同样是"`None` 先说、类型后说"。
2. **`max_depth` 为负数是静默返回 `None`**，与 `depth` 的"当场报错"不一致：`None`（没有路）
   与"参数错了"对调用方是两件事。裁定：负数当场报错（`_checked_hops` 一处校验、两处用）。
3. **`frontier = nxt`（集合）让遍历顺序不由接口定下来**：`shortest_path` 在"等长的多条路"里
   取哪条前驱，就取决于 `set` 的迭代顺序。改成**列表**（发现顺序 = `out_neighbors` 的返回顺序），
   并加一条用例把"等长两条路取先被发现的那条"钉住（把队列换成栈的变异体 M19 在这里被杀）。

**推论给 Task 8 / 9 / 14**：

1. **凡是"逐跳/分批"的读数，先写清两边数的是哪一个量**，再对拍。这一条在真数据上当场兑现：
   两个量差 82 个计数，而"总数对得上"会把它盖住。
2. **Task 8 的 I-MODEL 校验**若要用遍历（例如"从图模型能不能回到关系/向量两侧"），
   逐跳读数同样要说清是哪一种；`edge_count` / `edge_records()` / 两份 CSR 三者一起对时，
   遍历**只**通过 `out_neighbors`（这一层不碰 CSR，G109 推论 1 不变）。
3. spec §5.3.1 那张 `EntityKey ↔ node_id` 持久映射段仍然不归 Task 7：本 Task 的
   `_real_follow_graph` 用**测试内的局部双射**把真数据装进边段（任一双射都不改变层结构），
   交付的 `traverse` 只认整数端点。

**证据**：`tests/test_traverse.py` **33 条**（逐跳逐条对拍合成图 + 40 起点×4 深度的随机图 +
真数据 4,115 条边、遍历形状四条读数、分层语义、最短路、每个参数的校验）；
`scripts/mutation_line5_task7_traverse.py` **23 条变异 + 2 条反向 canary**，实测
**23/23 杀死、2 条反向 canary 存活**（每条先用 `inspect.getsource` + `sentidb.__file__`
证明真的被加载；存活那两条按规矩跑了全量：**1729 passed, 1 deselected**）；
三个一次性证据脚本在 `_scratch/` 下，不入库——读数都写进了上面几张表。

---

**G111 —— Task 8 的样例调的是 **Task 9** 的接口（而 Task 8 排在它前面）；计划自己的两条判据互相矛盾（干净库永远不 ok、单条校验那条恒真）；"报得太多"这一头与 I-MODEL 的第二句计划里一条判据都没有。**

> 编号说明：**G110 已经被 Task 7 用了**（它在 Task 7 那一节与 `tests/test_traverse.py` 里
> 被引用了十几次），所以本 Task 从 **G111** 接着编。

**现象一（顺序反了：样例调的是还没落地的接口）**：计划的 Task 8 Step 1/Step 2 这样用：

```python
s.put(EntityKey("answer", 1), row={"body_text": "x"}, vector=[0.1, 0.2])   # ① Task 9 的交付物
s.drop_vector_projection_for_test(EntityKey("answer", 2))                  # ② 不存在
if k.has_vector and not self._has_vector(k): ...                           # ③ 不存在
keys |= set(self._vector_keys()); keys |= set(self._graph_keys())          # ④ 不存在
```

`put()` 是 Task 9（"一次 `put()` 落三个投影"）的交付物，今天的 `MultiModelStore` 只有**关系
投影**（Task 5）——按原文写，第一条用例红在 `AttributeError` 上，而不是红在断言上。
`_has_row` / `_row_keys` / `_vector_keys` / `_graph_keys` / `_has_graph` 这五个私有名，
计划里从没写过定义。

**裁定一：Task 8 定的是「校验侧的协议」，投影由调用方接进来。** 一个投影只要回答
`name` / `kinds()` / `keys()` / `contains(key)`；行投影内置（它就是行段），向量投影与图投影
由 **Task 9 的 `put()`** 接上。用例里的向量投影是一个**读盘上真实身份表**的提供者（不是
mock）：删掉一行就少一条键——"这条实体没有向量投影"与"校验没看"因此分得开。

**现象二（计划自己的两条判据互相矛盾）**：

1. `if not self._has_graph(k): missing.append("graph")` 会把**每一条实体**都报成缺图投影
   ⇒ `test_a_clean_store_has_every_projection`（它要 `report.ok`）**永远红**。
   真值：只有 `follow` 那种"既没有行形态、又不可向量化"的实体才有图投影（由
   `identity.HAS_ROW` / `VECTORIZABLE` 两个注册表推出来，**不在这里重抄一遍**）。
2. 判据表第 3 行"`verify(key)` 忽略参数、总查全库"挂在 `test_a_single_entity_can_be_verified`
   上，而那条夹具里**全库只有一条实体**——"全库有缺口"这个前提永远不成立，变异照样活。
   （与 G104/G105 那两条"变异表配错用例"同一类。）

**现象三（"报得太多"那一头没人管）**：计划里能报缺口的那两条断的是 `any(...)`；一个
"把所有实体都报成缺投影"的实现同样满足它，而"干净库 ok"那几条按现象二本来就红。

**裁定二：每条"报缺口"的用例断的是完整的缺口集合**（`report.gaps == (Gap(k, ("vector",)),)`），
**并同时断正面读数**（`checked` / `projections` / `hits`）；"报得太多"另有一条专门的用例
（`user` 不可向量化 ⇒ 不许被要求有向量）。干净库那条不只断 `ok`，还断
`unverified == ("vector",)`。

**裁定三（计划没写、但这条不变量必须有的一头）：`unverified` 与 `ok` 分开。**
`ok` 只管"验过的没有缺口"；`unverified` 说"这个库该验、但今天没有投影可验的是什么"。
合成一个布尔量的话，**"我没发现问题"与"我没有全验"就分不开了**——而这两句话在生产里
必须分得开。

**现象四（I-MODEL 的第二句没人管）**："封存段的派生结构与事实来源逐条相符"在计划的样例里
一条判据都没有，而 G109 推论 2 明确把图侧那一半留给了 Task 8
（`edge_count` / `edge_records()` / 两份 CSR 三者一起对）。

**裁定四：派生的那一半查两层。**

- **关系侧**：每一列单独报 `index:<列>`。四条注入各自有用例：删掉索引文件、条目指向墓碑行、
  条目指向另一条实体的行、条目只对上值对不上身份（`voteup_count = 0` 在真数据里有 368 条，
  **同值不是罕见情形**）。**校验绝不顺手重建索引**（读路径不留新文件，与 G109 裁定 3 同一条）。
- **图侧**：`graph_gaps(segment)` 逐条比"每个节点的边号列表"。**只比条目数不够**：把一条条目
  从节点 A 挪到节点 B（总数一个不少）会让任意查询少一条边而**不报错**。
  **读盘不读内存**：`GraphSegment` 会缓存解出来的 CSR，校验要看盘上那一份——不然"删掉派生
  结构"这件事在校验里观测不到。

**本 Task 自己撞出来的一条恒真断言（记下来，免得下一轮再写一遍）**：第一版写了
`assert segment.edge_count == len(segment.edge_records())`——那正是 G109 推论 2 那句
"三者一起对"的字面读法，而它**恒真**：`edge_records()` 就是
`[edge_at(i) for i in range(edge_count)]`，两者同源。真正独立的两份东西是**边段与 CSR**。
（与 G105 那三条"空区间 / 空转"、G109 的"从不碰 CSR"是同一类。）

**裁定五：`nodes` 映射段（spec §5.3.1）不在本 Task 落——先报告，决定是"不现在做"。**
理由：它是一张**要与其它段在同一个提交点提交**的持久表，而 `MultiModelStore` 今天**还没有
提交点**（行段直接追加、索引各是一个文件）；单独发明一张"半个版本"的映射表会多出**第二个
写入口**，而那正是 Task 9 要收拢的东西。替代做法：**接了图段之后 `verify()` 把 `node` 放进
`unverified`**（显式说出来，不静默），实体级的边投影判据留给 Task 9/14。

**一条已知边界被 `verify()` 自动抓住了（如实记下）**：同一个身份写两遍、**重开之后**旧行
回来了（Task 5 的墓碑只在进程内有效），而它的索引项已经下掉 ⇒ 主键索引 1 条条目、活着的行
2 条。`verify()` 把这种状态报成"派生结构与事实来源对不上"（`structural`），
`test_the_known_del_boundary_shows_up_instead_of_being_silent` 钉着它；`.del` 接上来之后
那条用例要**主动改红**。

**推论给 Task 9 / 14**：

1. Task 9 的 `put()` 接三个投影时直接实现 `Projection` 协议（名字用 `"vector"` / `"node"`）；
   `attach_projection` 会替你挡住"接错线"（kind 与 `identity` 不一致、重名、"没接"被当成
   "一份都不缺"）。
2. `nodes` 映射段落地后，实体级的图投影判据是"每条边的两个端点都有 `node_id`，且
   `key_of(node_of(k)) == k`"（spec §5.3.1 的"反向也要有"），那时 `unverified` 里不再有 `node`。
3. 谁改 `_row_at` 对墓碑行的返回契约（现在是 `{}`），要同时看一眼 `_index_covers` 里那句
   `if not row`——它与紧随其后的身份比较**冗余**（M19 是**等价变异**，实测 SURVIVED：
   `{}.get(PK_COLUMN)` 是 `None`，身份比较照样拒），留着是防御而不是承重。

**证据**：`tests/test_i_model.py` **33 条**（三组读数各有多条独立判据：干净库 + 正面读数、
四种注入的缺口 + 报得太多、派生结构逐条、图侧 CSR 逐条、打开库时校验、接投影时的四处校验）；
`scripts/mutation_line5_task8_i_model.py` **38 条变异 + 2 条反向 canary**，实测
**37 条杀、1 条等价变异（M19）存活**、**2 条反向 canary 存活**（每条先用 `inspect.getsource`
+ `sentidb.__file__` 证明真的被加载，实测加载路径是工作区的 `src/sentidb/__init__.py`；
存活那些按规矩跑了全量：**1762 passed, 1 deselected**）。一次性证据脚本在 `_scratch/` 下，
不入库——读数都写进了上面几段。

---

**G112 —— 补记 Task 8 自己撞出来的那条**恒真**断言（`edge_count == len(edge_records())`）：G111 的正文里写着"见 G112"，而 G112 直到本 Task 才落地。**

**编号说明**：G111 那段末尾写着"**本 Task 自己撞出来的一条恒真断言**（记下来，免得下一轮
再写一遍）……见 G112"，源码 `graph_gaps` 的 docstring 里也写着"见 G112"。本 Task 按
"编号从 G112 起"执行，所以**先把它补在这里**（否则那两处引用指向一个不存在的条目）。

**那条断言是什么**：第一版写的是

```python
assert segment.edge_count == len(segment.edge_records())
```

它正是 G109 推论 2 那句"`edge_count`（文件）、`edge_records()`（文件）、两份 CSR 三者一起对"
的**字面读法**，而它**恒真**——`edge_records()` 就是 `[edge_at(i) for i in range(edge_count)]`，
两者同源（同一个文件、同一个 `st_size // 17`）。**真正独立的两份东西是边段与 CSR**，
所以 `graph_gaps` 最后比的是它们（逐条比每个节点的边号列表）。

**这条教训的一般形式**（本线已经栽过四次，都是同一形状）：

| 处 | 恒真的写法 | 为什么恒真 |
|---|---|---|
| G105 | `assert rows_after > rows_before`（空区间） | 两边数的不是同一个量 |
| G109 | "删掉 CSR、重建、答案相同" | 一个从不建也不读 CSR 的实现照样过 |
| G111 | `edge_count == len(edge_records())` | 两个读数同源 |
| G113 | "没提交的那条不在" | 一个"什么都没写"的实现照样过 |

写判据时该问的那句话是：**"什么样的错误实现也能让它通过？"**

---

**G113 —— Task 9 的样例：核心那条 kill 判据对四类错实现恒真、只测了一个方向、分不出"被杀"与"自己结束"；"一次目录提交"在这个模块落不下来；`nodes` 映射段计划里一步都没有；`out_neighbors` 的返回值与 spec §5.3.1 冲突；变异表那行在该设计里没有对应物。**

**现象一（最重：kill 那条判据恒真）**：计划原文那一条只有三句——

```python
assert again.get_row(EntityKey("answer", 1)) is not None   # 已提交的在
assert again.get_row(EntityKey("answer", 2)) is None       # 没提交的不在
assert again.verify().ok
```

**四类错实现也能全绿地过它**：

1. **停顿位置放错**（`_pause_before_commit` 落在任何写盘之前）：子进程确实停住、确实被
   kill，而第二条**从来就没写过**——"不在"是真的，但它证明不了"写了才不在"。
2. **只写行、不写向量**：`get_row(2)` 靠主键索引答（索引在提交之后才写），所以它仍然是
   `None`；`verify()` 只看 `gaps` 的话，一个"行投影写进了段、但没提交"的状态**照样
   `ok`**——`_live_rows` 是**扫段**的，扫到那条就没提交的行也算它活着。**只断这三句，
   半条实体在读数上就是一个完整实体。**
3. **`_pause_before_commit` 是空操作**：子进程在 20 秒内**正常结束**，而原文用
   `p.wait(timeout=20)` + `except TimeoutExpired` 来判断"它还在睡"——**"被杀"与"自己
   结束"在代码上走的是同一条路**（都不抛），只有后续断言在区分它们。
4. **永不提交**：第一句就红了，这一条原文能挡住。

**实测**（一次性证据脚本 `_scratch/prove_plan_task9_weak.py`：把计划 Step 1 那三条用例
**逐字**抽进 `_scratch/plan_task9_original_test.py`，再把"停顿落在写盘之前"那个错实现装上去
——与变异 M43 同一处改动）：

| | 读数 | 口径 |
|---|---|---|
| 计划原文那条（正确实现） | **`1 passed in 20.31s`** | 它要等满 20 秒的 `p.wait` 超时才去 kill |
| 本 Task 那条（正确实现） | **`1 passed in 0.36s`** | 轮询到"字节长出来了且提交点还是旧的"就动手 |
| 计划原文那条（**错实现**：停顿在写盘之前） | **`1 passed in 20.26s`** | **假阳性**：第二条从来没写过，"不在"当然成立 |
| 本 Task 那条（同一个错实现） | **`1 failed in 60.63s`** | 红在**夹具前提**："父进程没看到字节长出来" |

**这就是"判据本身错了"的现场**：两边的实现一模一样，差别只在判据——计划那一条对
"什么都没写"恒真，而它在**正确实现**上也是绿的，所以看不出任何异常。

**裁定一：判据必须是"两头 + 正面读数"**：

1. 杀之前轮询两类条件——**字节真的长出来了**（`answer.rows` / `vectors.seg` /
   `vectors.ids` 都大于子进程写下的快照）**且** `commit.json` 里还是**旧的**提交点。
   两个条件都满足才动手：这就是"它真的走到了写完了、还没提交那一刻"的可观测形式。
2. 杀之后断**完整的缺口集合 + 取回来的值**：`get_row(1)`、`get_vector(1)`、
   `not _has_vector(2)`、`get_row(2) is None`、`verify().ok and fully_verified`。
3. `dict(again.recovered_tails) == torn`，而 `torn` 是父进程**杀之前**亲眼在盘上量到的
   增长量。**"写了又截掉"与"根本没写"因此分得开**，而那正是第 1 类错实现的藏身处。
4. **另一个方向**：`_pause_after_commit=True`（提交与派生结构都做完之后停住）⇒ 被杀之后
   该实体**三投影全在**、`recovered_tails == []`。少了这半边，一个"永远不提交、什么都
   不留"的实现全绿。

**现象二（"一次目录提交"在本模块落不下来）**：计划的实现要点写"三个投影各自写进临时文件
…… 全部写完 ⇒ 一次目录提交（`SegmentDirectory.commit()`）"。**那一句在本模块落不下来**：
`SegmentDirectory` 管的是 `seg-NNNN.*` 那套段文件，而 `MultiModelStore` 从 Task 5 起就是
`<kind>.rows` + `idx-<表>-<列>.btree` 的固定布局——**它根本没有段表**。G109 推论 3 说的
"路径已经只在一处拼"是**边段**的 CSR 路径，与"统一提交挂到 `SegmentDirectory`"是两件事。

**裁定二：用同一条裁定的另一个落点——`commit.json`**（每份追加式投影**已提交的字节
长度** + `vector_dim` / `vector_dead` / `nodes_next` 三张小表，`.tmp` + `os.replace`
一次换掉）。机制与原子性论证与线 3 的 `manifest.json` 一字不差：

    崩在提交前 ⇒ 尾巴是孤儿（进程内失败当场截掉，被 kill 则下次打开时截掉）
    崩在提交后 ⇒ 提交过的一整份可见
    两者都绝不会被读，因为读取入口只有"提交点里说有的那些字节"

**两个推论**：① **按字节切，不按行数**（按行数的话第 N 行会取到别人的数据，而那种错
在数值上完全看不出来）；② **先 fsync 数据、再换提交点**（反过来会留下一个指向"还没落盘的
字节"的提交点，表现成"读到半条 JSON"）。

**现象三（`nodes` 映射段计划里一步都没有）**：样例的 `put_edge("follow", "a"*32, "b"*32)`
要靠 `EntityKey → i64` 的映射才写得出来，而 spec §5.3.1 只说"由一张持久映射表负责"，
计划 Task 9 的 Step 里**没有这一步**（G111 裁定五把它推给了"Task 9/14"）。

**裁定三：本 Task 落地 `nodes.map`**（`{"node": i64, "kind": …, "src_id": …}` 一行一条，
节点号从 0 递增、分配后跨重开永不变、`nodes_next` 在提交点里，与边记录**同一次**
`os.replace`）。`unverified` 里 `node` 的语义因此变成两头都钉住：**有图段而没有映射段**
⇒ 进 `unverified`；**映射段缺了某个端点** ⇒ 那条边被逐条点名，而"从图查询拿到的结果回不到
身份"**当场报错**（静默返回空表就是 G109 现象三那类"静默吞边"）。

**现象四（返回值与 spec 冲突）**：样例断言 `"b" * 32 in s.out_neighbors("a" * 32)`
（裸 id 进、裸 id 出），而 spec §5.3.1 写着"**跨模型说话一律用 `EntityKey`**。`node_id`
是图的物理表示，不是身份"。

**裁定四：入参两种都收（`EntityKey` 或 `user_id` 字符串），返回 `EntityKey`。**
返回裸 id 会把"这是个用户"这条信息丢掉——而那个函数的存在意义正是"从图查询拿到的结果
要回到关系/向量两侧"。样例已就地改正。

**现象五（变异表那行在该设计里没有对应物）**：计划那行"边只写 out 邻接"——

**裁定五：改成"`in_neighbors` 直接返回 `out_neighbors`"**。理由是 spec §4.4"边是实体，
只存一份；两个方向的邻接是**指向它的索引**"：在这个设计里出/入邻接是**同一条记录的两个
方向**，两份 CSR 是封存时从边段**派生**的，所以"只写 out"这件事没有可写之处；而
"入邻接按 src 建"（或直接抄出邻接）照样能被那条用例杀掉（M33 实测 DEAD）。

**推论给 Task 10/11/14**：

1. **凡是"崩了就检查"的判据，先问"它真的走到那一步了吗"**——没有这一步，判据对
   "什么都没做"的实现恒真。这条在 Task 14 的整库装载演练里同样适用。
2. **提交点必须覆盖每一条写路径**（`put_row` 也是）。少一条，那条路上的数据会在下次打开时
   被当成孤儿尾巴截掉——**而"打开时截掉"这件事本身是静默的**。见 G114。
3. Task 14 的 SQLite oracle 逐行对拍要落在**投影**上，别落在"C 能不能按主键查到"上：
   本 Task 实测"行在段里、提交点里没有、索引里也没有"这个状态**只有提交点能分辨**。

**证据**：`tests/test_unified_commit.py` **39 条**（提交点的顺序与恢复、三种 kill、
向量投影的接入与"恰好一行"、`nodes` 映射段的四处校验与两条注入、接口的入口校验、
提交点的形状与读入校验、**第三个失败时刻**"提交点自己换不过去"、没被调用到的分支
各自一条）；`scripts/mutation_line5_task9_unified_commit.py` 的变异测量读数连着口径
写在下面。一次性证据脚本（三份）在 `_scratch/` 下，不入库。

**本 Task 的变异测量**（`scripts/mutation_line5_task9_unified_commit.py`）：

| | 读数 | 口径 |
|---|---|---|
| 变异条数 | **45 条变异 + 2 条反向 canary** | 编号 M01–M45、RC01/RC02 |
| "变异真的被加载"这道闸 | **47/47 通过** | 每条先用 `inspect.getsource` 找到自己的标记、并打印 `sentidb.__file__`（实测是工作区的 `src/sentidb/__init__.py`）；**没有一条 CANARY-FAILED** |
| 实测 | **43 条杀**（43/45） | 41 条被**目标用例**杀；没有一条靠"全量里碰巧红"才杀到 |
| 等价变异存活 | **2 条：M17、M45** | 见下面"两条已知的等价变异" |
| 反向 canary | **2/2 存活**（RC01/RC02） | 纯注释，行为一个字节都不变 |
| 存活那些按规矩跑全量 | **`1799 passed, 1 deselected`** | 每次跑全量前先做**还原后基线复核**：全量里红的用例先在还原后的树上再跑一遍，还原后也红的**不算这个变异杀的** |
| 三条"夹具前提"变异 | **M43/M44 被杀，红在前提上** | M43 红在"父进程没看到字节长出来"、M44 红在"失败信息里『这一笔已写』是空的"——**这正是现象一要钉的那件事** |
| 测量时的树 | **`86b56bf`** | 之后只**新增**了用例（`5e397b2` 的 4 条），**新增只会多杀、不会少杀**，所以上面的杀数是个**下界**；这两条等价变异没有被新增的用例碰到 |

**第一轮的两次逃生（如实记下来，因为改法比"用例松"更有信息量）**：

- **M03（派生结构挪到提交之前）第一次 SURVIVED**，连全量都绿。原因不是用例松，而是
  **`BTreeFile` 的写有 Python 层缓冲**：那条索引条目在子进程被杀时**根本没落盘**，
  所以"索引指向没提交的行"这件事在 kill 那条路上观测不到。修法不是放宽判据，而是**补上
  第三个失败时刻**——`test_a_commit_that_fails_leaves_no_trace_either`（注入 `os.replace`
  抛）：提交点自己失败时，索引里一条指向"提交点里没有的行"的条目都不许留（**读它是越界，
  不是少一行**）。补上之后 M03 当场 DEAD。
- **M17（`vector_live_rows` 不排除死行）SURVIVED**：它是**真的等价变异**（见下），如实留下。

**两条已知的等价变异（如实列出来，不写成"用例松"）**：

1. **M17**：`vector_live_rows` 返回的是 `身份 → 行号` 的**字典**，同一个身份只剩最后一行；
   而死行**从来不是**最后一行（`_append_vector` 先把旧的记死、再追加新的）。所以"排除
   死行"这一步在**可达状态**上观测不到——要让 M17 可观测，得注入"最后一行的行号出现在
   死行表里"那种状态，而写路径造不出来。同一处的可观测部分由 M16（忘了记死）与
   M10（死行表没进提交点）各自杀死。
2. **M45**（`_before_commit` 不 fsync）：进程被 kill 之后**页缓存还在**，所以"数据先落盘"
   这一步在这套判据里观测不到——它只对**整机断电**有意义，而那不在本 Task 能跑的范围里。
   可观测的那一半（"提交点在数据之后换"）由 M02/M03 杀死。

---

**G114 —— 统一提交把索引挪到提交**之后**，撞出一个既有缺陷：崩在提交之前会留下一个 **0 字节的 `.btree`**，而它会让库**读不开**。**

**现象**：写路径在提交**之前**就要创建索引文件——自愈填充（`_index_for_write`）必须在
新行落进段**之前**读行段，否则它会把刚写下的那一行也算成"已有的行"。而 `BTreeFile` 的
文件头是**第一条条目写下去的时候**才落的（`put` 里 `root_page_id == 0` 才 `_write_header`）。
于是"崩在提交之前"会在盘上留下一个 **0 字节**的 `idx-*.btree`。

原来的 `_index_if_present` 用一句 `p.is_file()` 判断"有没有这棵索引"，所以它**高高兴兴地
去开那个 0 字节的文件**，`_read_header` 当场抛：

```
ValueError: B+ 树文件头不完整：…/idx-answer-src_id.btree 只有 0 字节，文件头要 32 字节
```

**这不是"少一行"，是库打不开。** 而且它是**本 Task 自己造出来的新窗口**：原路径里
"创建文件"与"写第一条条目"是同一步（`put_row` 里 `_index_for_write` 之后紧跟着
`index.put(...)`），所以那个窗口本来小到不会被观测到。

**裁定**：**0 字节的 `.btree` = "还没有这棵索引"**。读路径退回全表扫（答案一模一样），
写路径把它重建出来。判据 `test_a_zero_byte_index_file_left_by_a_crash_is_not_a_broken_tree`
三句都要：读得出正确结果、`verify()` 把它报成缺派生结构（不是静默当成有索引）、
下一次写把它重建出来。

**顺带的一条（同样属于"提交点必须覆盖每一条写路径"）**：`put_row` 也必须进提交点。
不进的话，一个"建完库 → `put_row` 写了几行 → 重开"的库会在打开时**把那些行整段截掉**
（提交点说那些字节是 0），而截掉是静默的——`test_reopening_the_store_keeps_everything`
（Task 5）当场红，这也是"提交点覆盖到了哪一条写路径"唯一的可观测形式。

**证据**：变异 M41（`put_row` 不提交）与 M42（0 字节当树）各自被上面两条用例杀死；
`tests/test_unified_commit.py::test_a_real_process_kill_during_the_first_ever_put_commits_nothing`
是 M42 的第二条杀手（第一笔就被杀 ⇒ 没提交的东西不该被当成实体：`verify().checked == 0`）。
两条都在第一轮与第二轮变异测量里实测 DEAD（第二轮读数：43 杀 / 45 变异，两条等价变异
M17/M45 存活，两条反向 canary 存活）。

---

**G115 —— Task 10 的九处缺陷：枚举判据在收集期就炸（`P.Node` 不存在）、oracle 与它自己的模块都导不进来、三个接口不存在、两份模式之间那座桥一句没写；其中**三处会静默给出错答案**（`Or`/`Not` 的候选区间、开区间的魔数上界、缺列被 `row.get` 当 NULL），而"translate 改成渲染执行器"那句与计划自己的 Step 和既有用例互相矛盾。**

**现象一（判据本身跑不起来）**：Step 1 的枚举用例第一节就 `issubclass(c, P.Node)`，
而 `predicate.py` 里的公共基类叫 **`_Base`**——`Node` 这个名字从来没有过。
照抄的话那条用例在**收集期** `AttributeError`，红得毫无信息量（不是"哪个节点不支持"）。
**而且** `inspect.getmembers(P, inspect.isclass)` 会把 `datetime` 这类**导入进来的类**
一并捞出来（"按类枚举"必须只认 `_Base` 的子类）。

**裁定一**：枚举按 `predicate._Base` 的**真子类**，并且**覆盖面本身是一条判据**——
`NODE_SAMPLES` 的类型集合必须**恰好等于**语言里的节点类集合。原稿只断言"不抛就算过"，
往语言里加一种节点时它会**静默地继续绿**；现在加节点而没加样例**当场红**。
另外两条同样重要：**枚举的每一条都要与 oracle 逐行对拍**（恒返回 `[]` 的实现不抛，
原稿那条挡不住它）、**样例集合必须非空**（全空会让这一圈变成空转）。

**现象二（依赖了后面的 Task，与 G111 同形）**：样例写 `from tests.test_oracle import SqliteOracle`，
两处都错——① `tests/` **不是包**（`test_db.py` 为同一件事写过注释：会被 site-packages
里的同名包抢先命中），要写 `from test_oracle import …`；② `tests/test_oracle.py` 是
**Task 14 的产物**，Task 10 时还不存在。而 Task 10 的验收（"与 SQLite oracle 逐行相同"）
没有它就落不下来。

**裁定二**：`tests/test_oracle.py` 跟着本 Task 一起落（Task 14 直接用，别把它变成
被测代码的第二条路），并且它自己带**手工算出来的自检用例**——一个算错的 oracle 会让
所有对拍变成"两条路一样错"。

**现象三（三个接口不存在）**：`store.row_count(table)`（真名 `rows_in(kind)`）、
`store.all_rows(table)`（**当时根本没有**："全表扫"这个取数动作只有 `scan_index` 的
兜底里有一份，不是一条能断言的路径）、`planner.plan_access` 按 `answer.voteup_count` 问
（真名是 `answers` / `answer_id`，见现象六）。

**裁定三**：`MultiModelStore` 增 `all_rows(kind)`（全表扫的取数动作）、`kinds()`（声明序）、
`indexed_columns(kind)`（**声明**口径的"这一列能不能走索引"）。三者都有直接用例
（`test_all_rows_is_the_full_scan_reading` 等），因为它们正是"取数动作"这条判据的观测面。

**现象四（最重：会静默少返回行）**：原稿用 `cond = _collect(node)` 取"合取"，
再拿 `cond[0]` 定索引区间。根是 **`Or`** 时"第一支"**不是必要条件**：

```
answer.voteup_count > 250 or answer.comment_count = 0
  口径：30 行、voteup_count = i*10、comment_count = i % 5
  真值 10 条；按第一支的区间 [251, ∞) 取候选只剩 4 条 ⇒ 静默丢掉 6 条
  （1000/1005/1010/1015/1020/1025 —— 它们只靠第二支成立）
```

`Not` 同理（`not (col = 0)` 的补集不是任何单列区间）。

**裁定四**：`_pushdown_of` 只接受**顶层合取里的一支比较**（合取里每一支对命中的行都必须
为真 ⇒ 按它取候选不会少行，`_matches` 再逐行判定）；`Or`/`Not`/`!=`/文本/非整数一律
**全表扫且不问规划器**。判据是**正面读数**：`test_an_or_predicate_is_never_narrowed_by_one_of_its_branches`
断"只靠第二支成立的那些 id 必须在结果里"（原稿那种"OR 能跑"的写法对这一类错实现无感）。

**现象五（会静默少返回行）**：`_bounds(cond[0])` 隐含"两端都有值"，而谓词语言里
`> v` / `>= v` 是**开区间**。拿魔数顶替会漏行：`_sort_key` 的整数编码是
**位数前缀 + 十进制**（`1005 → "0041005"`），所以 `10**18` **挡不住 19 位的 `src_id`**
（实测真数据里的回答 id 是 19 位 `2077887321098265863` 量级；`_sort_key(10**18) = "0191000…"`,
`_sort_key(2077887321098265863) = "0192077…"`，字典序上后者**更大**）。

**裁定五**：**"无上界"要有语义上的写法**：`BTreeFile.range(..., high=None)` +
`MultiModelStore.scan_index(..., high=None)` = 沿叶子链一直走到头。判据两条：开区间在
两条路上（有索引 / 删掉索引）返回**逐条相同**，以及 `>= 100` 那条与 oracle 的对拍。

**现象六（会静默多返回行）**：`_matches` 用 `row.get(_column(node.field))`，而
`put_row` 收**部分字典**（行段里的行可以只有一部分列）。缺列时两边**答案相反且都不报错**：

| 写法 | 缺列时的 Python（`row.get`） | SQL（三值逻辑） |
|---|---|---|
| `col = 0` | `None == 0` → 假 | unknown ⇒ 行被排除 |
| `col != 0` | `None != 0` → **真** | unknown ⇒ 行被排除 |
| `not (col = 0)` | **真**（行被留下） | unknown ⇒ 行被排除 |
| `col in [1, 2]` | 假 | unknown ⇒ 行被排除 |

**裁定六**：缺列**当场报错**（不模仿三值逻辑、也不静默当 NULL）。判据
`test_a_row_missing_the_column_is_reported_instead_of_treated_as_null` 里**同时**拿 oracle
把"SQLite 那一侧确实静默排除"量出来——两边的分歧是**量过的**，不是推的。

**现象七（两份模式之间没有桥）**：`MultiModelStore` 用**单数 kind + `src_id`**
（`answer`），规划器读 `relational/schema` 用**复数表名 + 各自的主键列**
（`answers` / `answer_id`）。计划里一句都没写这件事，而它决定两件事：谓词里的
`answer.src_id > 1000` 会不会撞上"表 answers 没有这一列：src_id"，以及
**规划器判"这一列有没有索引"读的是哪一份声明**。

**裁定七**：`executor.RELATIONAL_TABLES` / `PK_COLUMNS` 是**唯一的桥**，并且把
**两份索引声明的差集**钉成一条判据（`test_the_two_index_declarations_differ_exactly_where_this_documents`）：

```
新库（DEFAULT_INDEXES）有、规划器（schema.INDEXES）看不见的：6 列
  user.follower_count, user.answer_count, question.created_at,
  answer.comment_count, article.like_count, pin.like_count
规划器说有的而新库没有的：0 列
主键：schema.indexes_on("answers", "answer_id") == () —— 关系侧不声明主键索引
      （SQLite 的主键索引是隐式 rowid），而新库里它是一棵真的 B+ 树
```

**方向一是当场报错**（`test_the_planner_choice_the_store_cannot_honour_is_reported`：
规划器说"有索引"而库里没有 ⇒ 报错，**不许静默退回全表扫**——静默退回会让"规划器的选择
被执行了"那句话变成假的）；**方向二是照做**（规划器看不见 `comment_count` 的索引 ⇒
全表扫，结果一样、取数更多）。两处都有读数（见下面那张表）。

**现象八（`_estimate` 不存在）**：原稿把 `selectivity=_estimate(store, table, cond)` 喂给
规划器，而 `_estimate` 计划里没有，且 Task 10 时**没有任何统计可接**（直方图在 Task 12）。

**裁定八**：换成显式参数 + 默认 `1.0`，并把口径写下来：**"上界口径：假定全都命中"**，
不是"估出来等于 1"。它对本 Task 的判据**不承重**——`planner` 的翻转点是 `s* = 8.61 > 1`
（`s = 1` 正是索引最不利的一端，而 `n_rows ≥ 3` 时索引仍然赢）。唯一会翻过来的是
`n_rows ≤ 2`（`crossover_rows(1.0) = 2.62`），而那正是"只换表大小"那条判据的现场。

**现象九（正文与自己的 Step、与既有用例矛盾）**：Task 10 开头写着
"`translate.py` 现在渲染 SQL；**乙里它改成渲染自研执行器的取数计划**"。而 ① Task 10 的
Files 与 Step 1–2 里都没有这一步；② `tests/test_translate.py` 的三十多条钉着 SQL 渲染
（"既有用例一条不删不放宽"）；③ spec §7.1 的原话是"谓词语言仍是唯一入口……**乙里加第三条**
（后端）"。三处合起来，那句是**错的**。

**裁定九**：**`translate` 一行不动**，执行器**直接吃 AST**。这正是"加第三条后端"的字面
意思，而"能渲染的必须能执行"这条要求因此落在**两条路各管一段**上：
`translate` 管 SQL 渲染（oracle 用），`executor` 管自研取数。两者的**运算符表**用
`set(executor._OPS) == set(translate._OP)` 对拍，节点覆盖面用**枚举用例**钉住。

**推论给后续 Task**：

1. **Task 11（连接真执行）**：本模块一次只扫一张表，多表谓词**当场报错**（判据两条：
   `test_a_multi_table_predicate_is_rejected`、`test_a_field_must_be_written_as_table_dot_column`）。
   连接执行器要用到本模块的 `_matches` 与 `_Pushdown` 时，**别把 `Or`/`Not` 又拒回去**
   （评审第 ⑨ 条的形状是"渲染得出来、执行不了"）；多表谓词的候选集合法性要重新论证一遍
   （跨表的合取支依然必要，但"推到哪一步"是 Task 11 的活）。
2. **Task 12（统计接上）**：`execute(..., selectivity=)` 就是那个入口，默认 `1.0` 是
   **待替换的上界口径**；接直方图时**别改默认值的方向**（把它改成"数出来的"会让
   `test_the_planner_choice_...` 的 `row_reads == 19` 那条变成对实现细节的断言）。
   另外**那两份索引声明要一起收口**（差集 6 列是钉住的），否则"规划器看不见库里的索引"
   这件事会一直在（结果对、取数多）。
3. **Task 13（多模型查询）**：`ExecResult.action` / `.choice` / `.row_reads` 就是
   "规划器真的决定了取数"的读数面；混合查询的 `EXPLAIN` 要报的必须是**这一次执行用的**
   那一份（与 `JoinResult.plan` 同一条纪律）。
4. **Task 14（oracle）**：`tests/test_oracle.py` **已经落地**（本 Task 落的），它的
   `load` 是"换掉"、`query` 收文本或 AST、`from_store` **只读行段**。往里加能力时
   守住那条边界：**oracle 不许调用被测代码**（`relational/translate.py` 也不能用——
   它渲染的是 `表.列` 那套名字，而倒进来的是 kind 那套；为了用它而改写谓词文本，
   就等于在 oracle 里做被测代码要做的事）。

**本 Task 的变异测量**（`scripts/mutation_line5_task10_executor.py`，测量时的树 `8866b1e`）：

| | 读数 | 口径 |
|---|---|---|
| 变异条数 | **34 条变异 + 2 条反向 canary** | 编号 M01–M34、RC01/RC02 |
| "变异真的被加载"这道闸 | **34/34 通过** | 每条先用 `inspect.getsource` 找到自己的标记、并打印 `sentidb.__file__`（实测 `D:\thinking\数据库\src\sentidb\__init__.py`，就是工作区）；`src/` 下的模块按模块名 import，`tests/` 下的按**文件路径** `importlib` 加载（见下面那段） |
| 实测 | **32 杀 / 34**（M01–M29、M31、M32、M33 全 DEAD） | **每一条都被目标用例杀**，没有一条靠"全量里碰巧红"才杀到 |
| 逃生者 | **2 条：M30、M34** | 两条都实测**行为等价**（差别不在答案上），逐条说明见下 |
| 反向 canary | **2/2 存活**（RC01/RC02） | 纯注释，行为一个字节都不变；存活时全量 `1860 passed, 1 deselected` |
| 存活那些按规矩跑全量 | **`1860 passed, 1 deselected`**（M30 `93.10s`、RC01 `94.34s`、RC02 `91.57s`、M34 `86.90s`） | 每次跑全量前先做**还原后基线复核**：全量里红的用例先在还原后的树上再跑一遍，还原后也红的**不算这个变异杀的** |
| 分几次跑 | M01–M31+RC（一次全量）、M32/M33（一次）、M34（一次） | 都在同一棵树 `8866b1e` 上；`git diff --quiet` 在跑之前与跑之后各核一次。接手时工作区**没有**残留变异体（`git grep -n MUTM -- src/` 为空） |
| 早前一轮（树 `56161a2`） | 30 杀 / 31、1 条逃生者 | 那棵树比 `8866b1e` 少三条用例（树层开区间、空合取、合取首支不是比较）；`56161a2` 的读数已被上面这一组取代 |

**两条逃生者（都实测为"行为等价"，如实留下）**：

1. **M30（`_pushdown_of` 挑最后一条能用的合取支）**：**允许的另一种实现**——合取里**每一支**
   对任何命中的行都必须为真，所以按任一支取候选都**不会少行**（最多候选集更宽、多读几行，
   而 `_matches` 照样把答案筛对）。实测全量 `1860 passed`，即**答案逐行仍与 oracle 相同**。
   要"杀掉"它只能把"挑第一条"这个**策略**写进判据（钉住某条 AND 谓词的 `row_reads`），
   那是把实现细节冻进用例；本 Task 的口径是"候选集必须**包含**全部答案"，不是"候选集必须最小"。
   **可观测的那一半**（"候选集宽到把答案漏掉"）由 M07 与 M11 各自杀死。
2. **M34（`_check_selectivity` 不校验范围）**：也是等价——**有下推**时规划器自己会校验
   （`plan_access` 里那条 `selectivity` 检查），**没有下推**时这个参数根本不参与
   （`Or`/`Not` 不问规划器）。所以删掉它只在"**报错文案来自谁**"上有差别（两句都是中文、
   都含 `selectivity`）。**如实报告：这一处不是承重的**——留着是为了口径统一（"参数合不合法"
   在入口一次说清），不是因为某条用例咬得住它。要让它"可观测"只能去断言报错**文案**，
   那是报告句，本 Task 不做。

**第一轮的四处骨架错误（如实记下来——它们的形状正是"判据自己错了"）**：

* **M26–M29 四条 `CANARY-FAILED`**：`tests/` 不是包，子进程 `import test_oracle` 直接
  失败。**那不是"变异没被加载"，是那道闸自己写错了。** 修法：`tests/` 下的模块按
  **文件路径** `importlib` 加载；而这条读数本身给了后续 Task 一条纪律——
  **`CANARY-FAILED` 永远当骨架错误看，绝不能读成"杀不掉"**。
* **M28、M31、M34 的替换串接不上锚点**（两个缩进少一层、M31 漏了锚点里的
  `return (0, value)`）：变异体**编不过** ⇒ 又是 `CANARY-FAILED`。修法：对齐之后按同一条
  目标用例重跑，三条都按预期落位（M28/M31 DEAD、M34 SURVIVED）。**四次都是骨架先红、
  判据后才说话**——这正是"金丝雀"该有的样子（G66 第 ③ 条）。

**本 Task 的三条判据读数**（`scripts/measure_line5_task10_executor.py` 现跑，口径随读数写）：

**（一）枚举式判据——语言能构造的每一种节点**（夹具：30 行，`voteup_count = i*10`、
`comment_count = i % 5`；`候选取数` 口径 = 一次 `_row_at` 算一次）：

| 节点类 | 样例 | 取数动作 | 候选取数 | 命中 | oracle | 相同 |
|---|---|---|---|---|---|---|
| `Compare` | `voteup_count > 100` | index | 19 | 19 | 19 | ✓ |
| `InSet` | `voteup_count in [0, 10]` | scan | 30 | 2 | 2 | ✓ |
| `InSet`(negated) | `voteup_count not in [0, 10]` | scan | 30 | 28 | 28 | ✓ |
| `And` | `voteup_count > 0 and comment_count = 0` | index | 29 | 5 | 5 | ✓ |
| `Or` | `voteup_count > 250 or comment_count = 0` | scan | 30 | 10 | 10 | ✓ |
| `Not` | `not comment_count = 0` | scan | 30 | 24 | 24 | ✓ |

**（二）与 SQLite oracle 逐行对拍的 17 条谓词**（全部逐行相同；下表是每条的动作与取数口径）：

```
index  19  voteup_count > 100          | index 20  voteup_count >= 100
index  10  voteup_count < 100          | index 11  voteup_count <= 100
index   1  voteup_count = 100          | scan  30  voteup_count != 100
index  19  > 100 and comment_count = 0 | scan  30  > 250 or comment_count = 0
scan   30  not comment_count = 0       | scan  30  voteup_count in [0, 100, 200]
scan   30  voteup_count not in [0, 100]| scan  30  voteup_count in []
scan   30  voteup_count not in []      | scan  30  src_id >= 1025
scan   30  body_text = '正文 7'         | index 19  > 100 and (comment_count = 0 or = 4)
index  19  not comment_count = 0 and voteup_count > 100
```

**（三）"规划器的选择真的决定取数动作"——四个方向**：

| 输入 | 规划器 | 实际取数动作 | 取数次数 |
|---|---|---|---|
| 把 `plan_access` 换成一味返回 `index` | index | **index**（存储层只调了 `scan_index`） | 19 |
| 把 `plan_access` 换成一味返回 `scan` | scan | **scan**（存储层只调了 `all_rows`） | 30（答案仍是同 19 条） |
| 真规划器：`voteup_count > 100`（30 行） | index | index | 19（口径：候选 = 值 ≥ 101 的行数） |
| 真规划器：`comment_count = 0`（30 行） | scan | scan | 30（规划器看不见库里那棵索引，见现象七） |
| 真规划器：同一个谓词，**2 行** | scan | scan | 2（`crossover_rows(1.0) = 2.62`） |
| 真规划器：同一个谓词，**3 行** | index | index | 2（候选 = 值 ≥ 1 的行数） |
| 删掉索引文件后：`voteup_count >= 100` | index | index（兜底全表扫） | 20 → 30，**答案逐条相同** |

---

**G116 —— Task 11 的自查块：三条裁定都对，但它自己还有八处要在实施时就地改正——两处是"判据仍然能被错实现过掉"，一处是自查块自己的事实错误（`tests/conftest.py` 不是新建、`def f(): """doc"""` 不是语法错误），一处是"两处互为冗余的守卫把一个变异体挡住了"。**

> 编号从 **G116** 起（G115 之后）。本节按"现象 + 实测 + 裁定 + 对后续 Task 的推论"写。

**现象一（自查块第一条裁定**是对的**，但它没说旧实现往哪去）**：裁定写着"`join.py` 改成消费
谓词 AST，**不再有 `where_sql`**"。这句话对 `join.py` 是对的，但 `where_sql` 的**调用方不止
`join.py`**：

```
src/sentidb/cli.py:132     from sentidb.relational.join import execute_join   （`--join` 子命令）
src/sentidb/db.py:63       from sentidb.relational.join import execute_join   （`_relational_part`）
tests/test_join.py:34      from sentidb.relational.join import execute_join, plan_join
```

**裁定**：线 4 那版 SQLite 实现**原样搬到 `src/sentidb/relational/sqlite_join.py`**（连
`_DEFAULT_CHUNK` / `_split_conjuncts` / `_split_params` / `_refs_of` / `_resolve_select` 一起），
三个调用方各改一行 import。**实测**：`tests/test_join.py` **28 条一字未改**（只换 import 那一行）
全部通过——"既有用例一条不删不放宽"因此是**字面成立**的，不是"改写之后差不多"。
`join.plan_join` 留在 `join.py`（两套表名都认，两条执行路共用）。

**现象二（新签名漏了三件事）**：自查块第二节给的新签名是完整的 Python，但它没说清楚
**表名用哪一套**、**返回什么形状**、**默认估计是什么口径**。三件事都必须在动手前定，否则
实施时会各挑一个"看起来合理"的答案：

| 没说的 | 裁定 | 硬约束是什么 |
|---|---|---|
| 表名 | **存储层的 kind**（`answer`/`user`/`question`，主键列 `src_id`） | `executor.execute` 的字段名只认这一套：它把 `表.列` 的前缀直接当 kind 交给 `store.all_rows/scan_index`。用 schema 的复数名会立刻多一层翻译（而 G115 裁定七说那座桥只该有一处） |
| 返回形状 | 全部列，键是 **`表.列`** | 签名删掉了线 4 的 `select`；而"默认只取基表主键"那条窄路会让 Task 13 拿不到 `voteup_count`/`author_id`。限定键之后 `answer.created_at` 与 `question.created_at` 不再重名——线 4 那条"`SELECT *` 会静默丢列"的理由在这个形状下**不存在**了 |
| 默认估计 | 常数 `1.0`，口径是**上界口径**（"假定全都命中"） | 与 `executor.execute(selectivity=None)` **同一句话**。两处默认值口径不一样的话，"规划器为什么选这条"会取决于调用方走的是哪条路 |

**现象三（自查块第四节有三行与事实不符）**：

| 自查块写的 | 实测 | 严重性 |
|---|---|---|
| `tests/conftest.py`（新，放共用 fixture） | **它已经存在**（56 行：`keyword_embedding` / `ivf_worthy_small_segments`） | 只是 Files 里多写了一个"新"字；但跟着它来的那句"跨文件 fixture 要用 conftest"会把人引到错的方向——本节要的**不是** `both`（那是"单表 30 行 `answer`"的夹具），三表连接要 user/question/answer 三张表，所以新文件自带 `world` |
| `test_the_estimate_differs_from_the_actual_count`："**只有 docstring，没有体**——语法错误，`pytest` 直接 collection error" | ① 本节样例里**根本没有这个函数**（全计划只在自查块这一行里出现）；② `def f(): """doc"""` **是合法 Python**，pytest 会**收集并通过**它 | **这两件事的严重性正好相反**：collection error 看得见，"一条永远绿的用例"看不见——自查块把后者写成了前者，等于把"这条判据是空转"这个真问题降级成"打错字了" |
| `from tests.test_oracle import SqliteOracle` ⇒ "改成 conftest 里的 fixture，或 `importlib` 按路径加载" | import 那句诊断**对**（`tests` 不是包），但**修法不适用**：`SqliteOracle` 是**单表**的（`__init__(table=…)`，`_column_of(field, table)` 要求字段的表名**等于**这张表），三表连接它渲染不出来；`test_oracle._where_sql` 同样只按一张表渲染 | 正确的修法是**本节自带一个三表 oracle**（40 行：建表**不声明类型**、`WHERE` 片段**手写**）。"在一个 oracle 里做被测代码要做的事"（改写谓词文本）恰好会毁掉独立真值 |

**现象四（自查块第三节那条替代判据仍然不够——本线最重的那一类）**：自查块把
`spent <= len(rows) + 3` 换成"两次同一种操作的增量相等 + `assert calls`"，方向是对的。
**但一个"调了 `selectivity_of`、然后把返回值扔掉"的实现照样过它**：`calls` 非空 ✓、
两次 `row_reads` 增量相等 ✓（因为它压根没用估计，两次都走同一条路）。

**裁定**：补第二条判据——**估计真的决定顺序**，而且要断**两个具体顺序**，不是"两者不相等"
（后者对一个恒返回常数的实现也是真的）：

```python
lo = execute_join(..., selectivity_of=lambda t, *a: 0.05 if t == "answer" else 1.0)
hi = execute_join(..., selectivity_of=lambda *a: 1.0)
assert lo.order[0] == "answer"      # 估成 5% 的表必须打头
assert hi.order[0] == "question"    # 全按 1.0 估时起点该是 6 行的小表
assert ids(lo) == ids(hi)           # 换了估计不许换答案
```

**实测**：变异 M03（`_table_estimate` 里"问了但返回 1.0"）**DEAD**，杀它的正是这一条；
在补这一条之前，M03 只会被"顺序恰好变了"偶然碰到（而本夹具里它不会）。

**现象五（自查块第五节第 2 条要补口径）**："第一步的取数次数 < 该表全表行数"这条本身对，
但**要先钉住估计函数**：不加谓词那一次会因为估计变了而**换一张表打头**（实测：`where=None`
时起点从 `answer` 换成 `question`），于是两个"第一步"不是同一个东西——那正是 G7/G110 那条
"两个不同源的量比大小"的形状。裁定：同一组读数里 `selectivity_of` 让 `answer` 估成 5%，
**两次的第一步都是它**，再把"下推 19 / 不下推 30"两个数都报出来，且 19 必须等于 oracle
数出来的命中行数。

**现象六（"两处互为冗余的守卫"把一个变异体挡住了——本 Task 自己撞出来的）**：
NULL 连接键在实现里有**两处**守卫：收集探测键时 `if value is None: continue`，
以及连接循环里 `if value is None: continue`。**任一处单独存在都足以给出正确答案**
（键集里没有 `None` ⇒ `index` 里就没有 `None` 这个键；反过来，循环跳过 `None` ⇒
`index[None]` 永远不会被查）。实测：变异 **M16**（去掉**收集键**那一处）第一轮 **SURVIVED**
——因为循环里那一处替它挡了，答案逐行仍然与 oracle 相同。

**裁定**：**只留一处守卫**（留下收集键那一处：它同时省掉"拿 NULL 去全表扫一遍"的开销），
循环里那一处删掉，并把这条推理写进注释。**实测**：删掉之后 M16 当场 DEAD
（答案里多出"NULL 匹配上 NULL"的行）。这条的一般形式值得记下来——
**冗余守卫会让变异体活下来，而它掩盖的不是"用例松"，是"这段代码有一半没人测"**。

**现象七（实施中撞出来、计划与自查块都没写的三处）**：

1. **`_tables_of` 的"对端列归谁"原来把被并入的那张表自己也算进去了。**
   `joins` 的一项读作 `J.C_own = X.C_other`，`X` 是**别的**那张表；而 holders 原来在
   **全部**表里找 `C_other`。于是 `("answer","src_id","author_id")`（answer 的回答挂到
   某个 user 上）会拿 `answer.author_id` 去和 **`answer.src_id`** 比亲和性——一次平白的
   拒绝（TEXT vs INTEGER），而真正的对端是 `user.src_id`。**裁定**：holders 排除 `table`
   自己。**实测**：`tests/test_join.py` 28 条全绿（既有行为不变），
   而 `execute_join(base="user", joins=[("answer","src_id","author_id")])` 从此可用。
2. **kind 空间的主键列叫 `src_id`，关系侧叫各自的名字**（G115 现象七那座桥的第二次现场）。
   连接器要判"连接键那一列在不在""这一列归谁"，就必须问**库**：
   `MultiModelStore` 新增 `columns_of(kind)`（与 `indexed_columns` 同一条口径：**声明**，
   不是"扫一遍行段看看有什么列"——后者在空库上给出空元组，那正是"连接键拼错了"会被
   静默放行的形状）。拿 `DEFAULT_SCHEMA` 顶替的后果在**自定义 schema** 的库上会显形：
   轻则报错指错方向，重则把连接键判给错的那张表（**静默接错**）。变异 **M09**（回落
   `DEFAULT_SCHEMA`）与 **M27**（扫行段）都被直接用例杀死。
   同理，亲和性要靠 `executor.PK_COLUMNS` 才查得到 `answer.src_id` 的类型——少了它
   `_declared_type` 返回 `None`，整条检查**被静默跳过**（变异 **M08** 钉住）。
3. **kind 空间里每一张表的主键都叫 `src_id`** ⇒ `joins` 的"对端列"写 `src_id` 时，若
   已解析集合里有两张表都有它，归属是"先遇到的那张"。这是线 4 "对端表不用写"那条设计的
   固有边界，**本轮不动**：`_edge_to` 取"第一张拥有该列的表"正是自然写法
   `("answers","question_id","question_id")` 赖以工作的机制（改成"必须唯一"会把它拒掉）。
   **记在这里的作业纪律**：写 kind 空间的 `joins` 时优先用**非主键**的连接列
   （`author_id` / `question_id`），像 Task 13 那样。

**现象八（骨架错误两次，都是同一个形状）**：M13 与 M23 的替换串**没覆盖整条 `raise` 语句**
（只换了它的前两/三行），留下悬空的一行 f-string ⇒ `IndentationError` ⇒ 两条都报
`CANARY-FAILED`。**按规矩当骨架错误处理**（G105 推论 3、Task 10 第一轮那四条同一件事）：
把锚点扩到整条语句、替换串补上 `pass`/`raise`，重跑 ⇒ 两条都 **DEAD**。
**`CANARY-FAILED` 绝不能读成"杀不掉"**——这一次它又一次是对的。

**本 Task 的变异测量**（`scripts/mutation_line5_task11_join.py`，测量时的树 `2e4cabb`）：

| | 读数 | 口径 |
|---|---|---|
| 变异条数 | **27 条变异 + 2 条反向 canary** | 编号 M01–M27、RC01/RC02 |
| "变异真的被加载"这道闸 | **27/27 通过** | 每条先用 `inspect.getsource` 找到自己的标记、并打印 `sentidb.__file__`（实测 `D:\thinking\数据库\src\sentidb\__init__.py`，就是工作区） |
| 实测 | **27 杀 / 27** | 每一条都被**目标用例**杀，没有一条靠"全量里碰巧红"才杀到 |
| 逃生者 | **0 条**（第一轮有 1 条：M16，是"冗余守卫"造成的，已按现象六删掉冗余那处） | — |
| 反向 canary | **2/2 存活**（RC01/RC02） | 纯注释，行为一个字节都不变；存活时全量 `1899 passed, 1 deselected` |
| 存活那些按规矩跑全量 | **`1899 passed, 1 deselected`**（定稿那一轮：RC01 `96.66s`、RC02 `93.86s`） | 每次跑全量前先做**还原后基线复核**：全量里红的用例先在还原后的树上再跑一遍，还原后也红的**不算这个变异杀的** |
| 分几次跑 | **四次全量**：第一轮（27+2，撞出 M16 一棵逃生者 + M13/M23 两条骨架错误）、第二轮（撞出 M13 的另一半骨架错误）、第三轮、第四轮（定稿树） | 每一轮都在**同一棵树**上；`git diff --quiet` 在跑之前与跑之后各核一次。接手时工作区**没有**残留变异体（`git grep -n MUTM -- src/` 为空）；每轮跑完都核对还原 |
| 接手 / 交出的基线 | **`1860 passed, 1 deselected`** → **`1899 passed, 1 deselected`**（+39） | `tests/test_join_exec.py` 38 条 + `tests/test_executor.py` 1 条（`columns_of`）；既有用例**一条不删不放宽**（`tests/test_join.py` 只改了一行 import） |

**四条判据的读数**（`scripts/measure_line5_task11_join.py` 现跑；夹具：user 12 / question 6 /
answer 30，口径见该脚本头部）：

**（一）逐行对拍**（三表连接 × 四种 `selectivity_of`；口径：`answer.src_id` 的排序列表）：

```
answer.voteup_count > 100          oracle= 19 | s=0.01 ✓ 19 | s=0.1 ✓ 19 | s=0.5 ✓ 19 | s=1.0 ✓ 19
answer.comment_count = 0           oracle=  6 | s=0.01 ✓  6 | s=0.1 ✓  6 | s=0.5 ✓  6 | s=1.0 ✓  6
> 100 and comment_count = 0        oracle=  3 | s=0.01 ✓  3 | s=0.1 ✓  3 | s=0.5 ✓  3 | s=1.0 ✓  3
> 250 or  comment_count = 0        oracle= 10 | s=0.01 ✓ 10 | s=0.1 ✓ 10 | s=0.5 ✓ 10 | s=1.0 ✓ 10
```

**（二）不为估而数**（口径：`row_reads` 的增量，一次 `_row_at` 算一次）：
纯估计函数 **175**；带"计数"估计函数 **175**（估计函数被调 **17** 次）⇒ 相等、非空转。

**（三）连接顺序改变取数**（口径：`JoinResult.fetches`，表→次数）：

| 计划 | 顺序 | 取数 |
|---|---|---|
| 真 `plan_join`（`answer` 估 5%） | `answer → question → user` | `{answer: 19, question: 36, user: 120}`（合计 175） |
| 换成一味 `user` 打头 | `user → answer → question` | `{user: 12, answer: 228, question: 36}`（合计 276） |

表→次数**换了人**，答案逐条相同。

**（四）谓词下推**（口径：第一步的取数次数 vs 该表全表行数）：`answer` 全表 **30** 行；
下推时第一步 = `answer`、取数 **19** = oracle 命中行数；不加谓词时 `answer` 那一步 **30**
（口径：6 个问题键 × 每键命中 5 条）。

**（五）索引探测的正面读数**：`question.src_id = 3001` ⇒ 顺序 `question → answer`、
取数 `{question: 6, answer: 5}`（questions 全表 6 行、answer 全表 30 行）。

**推论给 Task 12/13/14**：

1. **Task 12**：直方图接到 `execute_join(..., selectivity_of=…)` 这个**注入点**上（它被问两处：
   每张表的合取比较 → 顺序；每个探测键 → 索引还是全表扫）。**别改默认值的方向**——
   默认 `1.0` 是"上界口径"，不是"估出来等于 1"。
2. **Task 12 还有一条现成的作业**：`join.py` 里那句"本项目没有直方图"已经**删掉了**
   （它现在是假的）：`_every_row` 的 docstring 与模块文档都写着"Task 12 把直方图接到这里"。
3. **Task 13**：`JoinResult.order` / `.fetches` / `.plan` 就是"连接顺序真的决定了取数"的读数面，
   与 Task 10 的 `ExecResult.action`/`.choice`/`.row_reads` 同形。写 kind 空间的 `joins` 时
   优先用**非主键**连接列（现象七第 3 条）。
4. **Task 14**：oracle 逐行对拍要**自带一个多表 oracle**（`SqliteOracle` 是单表的），
   并且守住那条边界——**oracle 不许调用被测代码**，也不要去复用它那个只按一张表渲染的
   `_where_sql`。

---

**G117 —— Task 12 的样例有三处跑不起来（其中一条是"夹具根本不存在"）、一处判据挡不住错实现，
而 ⚠️ 块里"Task 11 的用例钉着那个默认值"这句**经实测不成立**（补完判据之后它才是真的）。
另外 `Files:` 与 Step 2-4 都指向一个本 Task 一个字都没改的文件。**

编号从 **G117** 起（G116 之后）。本节按"现象 + 实测 + 裁定 + 对后续 Task 的推论"写。

**现象一：样例收的 `store` 夹具在仓库里不存在。**
样例的 `def est(store, expr)` 与四条用例都收一个 `store` 夹具，而 `tests/conftest.py`
（56 行）只有 `keyword_embedding` 与 `ivf_worthy_small_segments` 两个夹具。
实测：`python -m pytest --fixtures -q tests/test_stats_to_planner.py` 的
"fixtures defined from conftest" 那一段只有 `keyword_embedding`；模块里的
`dir(conftest)` 也没有 `store`。照抄 ⇒ 四条用例全部 `fixture 'store' not found`
（**收集期就红，一条都跑不到**）。
**裁定**：夹具自己建（与 Task 11 的 `world` 同档：answer 30 / user 12 / question 6），
并且把三列的**统计形态**写成夹具的显式设计（一列分桶、一列精确取值计数、一列文本取值计数）。

**现象二：样例那个直方图的 `edges` 少一个端点——构造期就报错，不是"估出来不对"。**
样例写 `edges=(0, 100, 1000), counts=(80, 15, 5)`：3 个桶要 **4** 个端点。
实测：

```
>>> ColumnHistogram(kind="answer", column="voteup_count", n_rows=100,
...                 edges=(0, 100, 1000), counts=(80, 15, 5))
ValueError: answer.voteup_count 的列直方图自相矛盾：edges 有 3 个、counts 有 3 个
            （edges 必须比 counts 多一个）
```

同一个形状在原文另一处（`edges=(0, 1, 2), counts=(1, 1, 98)`）也对不上（那是 2 个桶给 3 个端点、
且合计 100 与夹具的 30 行无关）。
**裁定**：改成 `edges=(0, 100, 200, 300), counts=(25, 4, 1)`——3 个桶、4 个端点、
合计 **30 = 夹具的行数**，而且桶边界 `100` 恰好落在谓词端点上，于是"方向对不对"也能读到
（好的实现给 ≈5/30，把 `>` 写成 `<` 的实现给 ≈0.83）。**并且**：判据里那条
`assert before != after` 只断"变了"，一个"读了直方图但读反了"的实现照样过——
所以再加一句"**估出来该在 5/30 附近**"。

**现象三：`store.replace_column_histogram_for_test(...)` / `store.has_column_statistic(...)`
不存在，而且不该长在 store 上。**
采集在 `optimizer/stats.py`（`collect` 那一层），而 `MultiModelStore` 是**存储对象**、
不持有统计快照。把"换一份分布"挂到 store 上要引出第二条规则——"这份缓存什么时候失效"
——而它对"估得对不对"没有任何贡献，只是多一处会与数据不同步的状态。
**裁定**：改成**函数式**：`with_column_histogram(stats, 表, 列, edges=…, counts=…)` 返回
**副本**；`has_column_statistic` 在**快照**上问（`Statistics.has_column_statistic`）。
`store.column_statistics()` 这一行**留着**——它是对 `collect_relational(self)` 的一层转发，
Task 13 接起来因此只有一句。另外样例的 `est(store, expr)` 每次现采一份统计，于是
"换掉某一列"在它眼里根本不存在；`est` 必须收**一份统计对象**。

**现象四：第一条判据（"未知列不许被估成 1.0"）挡不住一类错实现，而且"未知"有两条来路。**
样例写 `assert s < 1.0 or store.has_column_statistic(...)`：
一个"对所有认不出的字段返回 0.5"的实现照样过（而且那个 `or` 的右半边是被测代码自己回答的，
它说"我有统计"就免检）。**裁定**：改成一件事被断三遍——
值 ≠ 1.0、**这一列**被记为没有统计、**理由带字段名被念出来**
（`explain_selectivity(...).unknown` / `.note`）。
而且"未知"有**两条来路**：**这一列没有统计**与**这一列的分布答不了这一问**
（文本列 `> 100`、分桶列 `> '正文'`）。两条要各说各的话——本 Task 实施时就撞了一次：
最初的 `note` 统说成"这些字段没有列统计可用"，把"我没数据"与"我答不了"混成了一件，
而那正是这一档要修的病的另一种形态。实测改成 `note` 说"这次估不了"、`reason` 分两条，
判据同时断 `"答不了" in reason` 与 `"没有列统计" not in reason`。

**现象五（⚠️ 自查块自己的事实错误）：⚠️ 块说"Task 11 的用例钉着它"——实测不成立。**
⚠️ 块那张表写着：`_every_row` / `selectivity=None` 那个 `1.0` **不许动**，
理由是"Task 11 的用例钉着它（'全按 1.0 估时起点该是那张 6 行的小表'）"。
而那条用例（`tests/test_join_exec.py::test_the_estimate_really_decides_the_order`）的 `hi` 那一次
传的是 **`selectivity_of=lambda *a: 1.0`（显式注入）**——它钉的是**注入点的语义**，
`_every_row` 那个默认值**一次都没被问到**。
实测（本 Task 变异 **M24**：把 `join._every_row` 的 `return 1.0` 改成 `return 0.333`）：

| 跑哪一份用例 | 读数 |
|---|---|
| Task 11 自己的 `tests/test_join_exec.py`（38 条） | **一条都不红**（`38 passed in 12.36s`） |
| 本 Task 补的判据（`…default_estimator_never_reads_the_column_statistics`） | **红**（DEAD） |

（M24 的完整 25 条那一轮跑在树 `0c830a7` 上；之后那条判据又补了一句"逐表估计行数"的
硬读数（口径：全按 1.0 ⇒ 每张表就是自己的行数 `{question:6, answer:30, user:12}`，
树 `1c1ca4f`），单独重跑 M24 仍是 **DEAD**。）

**裁定：⚠️ 块的结论（别动默认值）仍然正确，但它的证据是错的。**
按"发现自查块哪条错了，照样记 G 条目并就地改正"：⚠️ 块那一格已就地标注（划掉原证据、
写上实测读数与 G117 的编号），并且**补了一条判据**把这个默认值真正钉住——
库里有列统计时，"不注入"必须与"显式全按 1.0 估"**逐字相同**（顺序 + 每步估计行数 + `reason`），
而注入之后起点真的换人（`answer` 估 6 行、与 `question` 的 6 行打平 ⇒ 打平优先基表）。
**对后续 Task 的推论**：凡是"某条既有用例钉着它"这种话，**要指名道姓到用例**，
并当场看一眼那一行到底传了什么——"有测试文件覆盖"与"这个默认值被问到过"是两件事。

**现象六：`Files:` 与 Step 2-4 的 `git add` 都指向 `relational/planner.py`，而本 Task
一个字都没改它。**
⚠️ 自查块第四条已经裁定"实际做法是 Task 11 留的 `selectivity_of=` 注入点，而不是发明一个
`estimate_rows`"——那 planner.py 就自然不在改动面里。实交的改动面是：

| 文件 | 改什么 |
|---|---|
| `src/sentidb/optimizer/stats.py` | `ColumnHistogram`（+ 校验）、`Statistics.columns`、`collect_relational`、`Statistics.selectivity_of`、`explain_selectivity`、`_range`/`_equality` 的"未知"那一支、`to_json` 的拒绝、`_split_column` |
| `src/sentidb/multimodel.py` | `column_statistics()`（对 `collect_relational(self)` 的一层转发，局部 import） |
| `src/sentidb/relational/join.py` | 模块文档"选择性从哪来"改写 + `_every_row` 的 docstring 写明"这个默认值不许动"（**返回值一个字没改**） |
| `src/sentidb/db.py` | `_selectivity_of` 那个调用点（见现象七） |
| `tests/test_stats_to_planner.py` | 新（40 条） |
| `scripts/mutation_line5_task12_stats.py` | 新（25 变异 + 3 反向 canary） |

**没有** `relational/planner.py`。计划正文的 `Files:` 那一行与 Step 2-4 的 `git add` 已就地改正。

**现象七：`db._selectivity_of` 的提示在改后变成假话，而计划一处都没提这个调用点。**
那里写死一句 `"来源计数 + 时间直方图（and/or 用独立性假设）"`。改前它对
`answer.voteup_count > 100` 按 `1.0` 估（那句话本来就与事实不符，只是没人看出来）；
改后估计落在"未知列"的顶替值上，而提示还写着"来源计数 + 时间直方图"——**两个都没用上**。
**裁定**（仓库规矩第 1 条"每个调用点都要处理"）：那个调用点改用 `explain_selectivity`，
把 `estimate.unknown` 的说明接进 `predicate_note`；并补一条判据走真实门面
（`SentiDB.explain(..., where="answer.voteup_count > 100")`）断"提示里带着这一列的名字
与'没有列统计'"，同时断 `statistics.state == "fresh"`（夹具前提：这一份统计本身是好的）。

**现象八：计划实现要点表里的两个函数名已经不存在了（重构的结果，不是缺陷）。**
为了让"未知"能穿过 `And`/`Or`/`Not`/`InSet` 往上传，`_range_fraction` / `_equality_fraction`
改成返回一个小结果（`_Leaf`：`fraction` + `unknown`），名字收成 `_range` / `_equality`。
**公开面一个字没改**：`estimate_selectivity(predicate, stats) -> float` 仍是那个契约
（含 `1/n_live` 下界），另加 `explain_selectivity(predicate, stats) -> SelectivityEstimate`
给"带说明"的那一版——两个入口**共用一处算术**（否则"报出来的数"与"进代价模型的数"
会各算各的，而那两份真值不一致时什么都不会报错）。
**私有名本来就不该被判据钉**（本仓库的既有教训），所以这不是破坏，只是要与计划对齐。

**本 Task 的变异测量**（`scripts/mutation_line5_task12_stats.py`，测量时的树 `0c830a7`）：

| | 读数 | 口径 |
|---|---|---|
| 变异条数 | **25 条变异 + 3 条反向 canary** | 编号 M01–M25、RC01–RC03 |
| "变异真的被加载"这道闸 | **28/28 通过** | 每条用 `inspect.getsource` 找到自己的标记并打印 `sentidb.__file__`（实测 `D:\thinking\数据库\src\sentidb\__init__.py`） |
| 实测 | **25 杀 / 25** | 每一条都被**目标用例**杀（没有一条要靠"全量里碰巧红"） |
| 逃生者 | **0 条** | — |
| 反向 canary | **3/3 存活** | 纯注释；存活时全量 **`1939 passed, 1 deselected`**（RC01 124.54s / RC02 122.35s / RC03 129.12s） |
| `CANARY-FAILED` | **0 条** | — |
| 接手 / 交出的基线 | **`1899 passed, 1 deselected`** → **`1939 passed, 1 deselected`**（+40，全是新用例） | 既有用例**一条不删不放宽** |

（实现提交 `0c830a7`、判据补一句 `1c1ca4f`、本 G 条目 `docs(plan)` 单独一次提交。）

**四条判据的读数**（口径：30 行 `answer`；`est` = 命中比例，`actual` = 实测命中行数 ÷ 表行数）：

| 判据 | 改前 | 改后 | 实测 |
|---|---|---|---|
| 没有统计的列不许被估成 1.0 | `1.0` | **`1/3` + 一句"这一列没有列统计"** | `explain_selectivity(...).unknown == [answer.no_such_statistic_column]` |
| 换这一列的直方图 ⇒ 估计要变 | 不变（恒 1.0） | **0.6476 → 0.1653** | 换上去的分布说 5/30，估出来 0.1653 |
| 换别的列 ⇒ 这一列不许变 | 恒 1.0（"不变"是恒真的） | **0.6476 = 0.6476** | 前提：换的那一列自己真的变了（0.2 → 0.84） |
| 估计 ≠ 实测且误差有界 | `est = 1.0`，`actual = 0.6333` | **`est = 0.6476`，`actual = 0.6333`** | 19/30 行；差 0.014 |

**推论给 Task 13/14**：

1. **接关系侧估计只要一句**：`stats = store.column_statistics()` →
   `execute_join(..., selectivity_of=stats.selectivity_of)`。**别再造 `estimate_rows`**，
   也别去动 `None` / `_every_row` 那条默认路（现象五）。
2. **列统计不落盘**：`to_json` 遇到 `Statistics.columns` 非空**当场报错**（不许静默丢）。
   要落盘就得升 `STATS_FORMAT_VERSION` 并给 `from_json` 加解析与校验。
3. **判据要多问一句**："这个数是**查出来的**还是**顶替的**？"只断"值是多少"的判据
   挡不住"给个常数"的实现——`explain_selectivity(...).note` 就是回答这句话的地方。
4. **每个调用点都要处理**（现象七的现场）：改了估计的语义之后，
   凡是**打印**这个估计的地方都要跟着改，否则提示会变成假话。

---

**G118 —— Task 13 的样例有五处跑不起来（其中两处互相矛盾、一处让判据只剩一半）、自查块的第一条是**事实错误**，而"读数两两不同"那条补法**仍能被一个塞顺序名的实现过掉**；另外三处是计划没写、不写就落不下去的（嵌入模型、代价算术的第二份权威、`m` 那一次枚举的归属）。**

编号从 **G118** 起（G117 之后）。本节按"现象 + 实测 + 裁定 + 对后续 Task 的推论"写。
**实现提交 `03ec169`、关掉两个逃生者的那次 `5b2eebb`、本 G 条目单独一次 `docs(plan):` 提交。**

## 一、计划原文的样例（Step 1 / Step 2）里有五处跑不起来

### 现象一：`v["work"]` 打在返回值上，而返回值是一个 `list`

```python
runs = {o: mq.hybrid(..., order=o) for o in (...)}
work = {o: tuple(sorted(v["work"].items())) for o, v in runs.items()}   # ← TypeError
```

`v` 是返回的结果**列表**，`v["work"]` 是 `TypeError: list indices must be integers`。
而同一份样例的 Step 2 又写着"返回的**每一行**除结果列外，还带 `work`"——
两句话互相矛盾，而**两句都不对**：读数不是某一行的属性。

**裁定：`HybridResult`（`list` 的子类）带 `.work` / `.plan` / `.order` / `.candidates` /
`.returned` / `.exhausted`。** 这与 `join.JoinResult` / `executor.ExecResult` 是同一条纪律
（"用了哪条存取路径"必须是**这一次执行真的用了的**那一份）。`WORK_KEYS` 写在一处，
四个读数的口径写在 `HybridResult` 的 docstring 里。样例已就地改正。

### 现象二：`text=` 要一个嵌入模型，而 `MultiModelStore` **没有**

四条判据全用 `mq.hybrid(text="中美关税对市场的影响", …)`，而这个类从来只认向量
（`put(key, row=…, vector=…)`）——字符串到向量这一步**没有主体**。

**裁定：构造期可选注入 `embedding=`**（与 `SentiDB(data_dir, embedding=…)` 同一个做法），
校验它有一个可调用的 `embed(texts)`；`text=` 遇到没有模型时**当场报错**并指向两条出路
（给模型 / 给向量）。**绝不猜一个模型**：换一个模型就是换一个向量空间，分数会全变而不报错。
判据夹具走 `vector=`（确定性），另有一条专测 `text=`（与显式给向量**给出同一批结果**）。

### 现象三：`explain` 的签名少了 `order=` / `vector=`

原文 `def explain(self, text=None, *, follower, min_voteup=100, k=10) -> HybridPlan`。
`hybrid` 有这两个参数，而 `explain` 要回答的正是"**如果这么调**会走哪条路"；
只给向量的调用（不传 `text`）根本解释不了自己。

**裁定：`explain` 与 `hybrid` 收同一套参数**（查询向量不参与选路，但照样校验——
一份跑不起来的查询不该拿到一份计划）。

### 现象四：夹具一个都没定义

`mq` / `SEED_USER` / `Q` / `EntityKey` / `oracle` 在样例里全部是自由名。
这与 **G117 现象一**（Task 12 的样例收了一个不存在的 `store` 夹具）是同一个形状：
**样例收的夹具在仓库里不存在**。已实测：`tests/conftest.py` 里没有 `mq`、也没有 `oracle`。

**裁定：夹具自己写**（100 回答 / 6 问题 / 12 用户 / 2 条边），口径写进测试模块的 docstring
（读数必须连口径一起写）。

### 现象五：`test_the_same_query_without_the_relational_condition…` **只证明了"关注"那一维**

```python
a = {… mq.hybrid(text=…, follower=SEED_USER, k=10)}
b = {… mq.hybrid(text=…, follower=None,   k=10)}      # min_voteup 留在默认 100
```

两次调用**都**带着 `min_voteup=100`，所以这一条只说明"关注那一维筛掉了东西"。
一个把 `voteup_count > 100` 实现成**恒真**的实现照样过它（只要关注那一维是对的）——
而"范围"是这条查询三个维度里的一个。

**裁定**：补 `relational_part` 的两个口径（`follower=None` = 89 条 vs 没有关注对象 = 0 条，
两条都必须有读数、而且**不相等**），并补 `test_the_fixture_would_expose_an_unfiltered_top_k`：
**夹具前提**必须可观测——不加条件的那批 id 里真的有违反条件的行。没有这一条，
判据一（"每条都满足"）可以对着一个"全库最像的本来就是我关注的人"的夹具变绿。

## 二、自查块的第一条是事实错误，第三条的补法**仍然不够**

### 现象六：⚠️ 块说"**四处** `...` 是实参"——**样例代码块里一个 `...` 都没有**

⚠️ 块第一条写：

> `mq.hybrid(..., order="graph_first", k=10)` —— 这个 `...` 在函数调用里是 `Ellipsis` 对象……
> `mq.explain(...)` 同理。**四处都要写成真实参**。

**实测**（`git show HEAD:… | 切出 Task 13 一节`）：Step 1 那块样例里
"`...`"出现 **0** 次——四条用例写的都是
`mq.hybrid(text="中美关税对市场的影响", follower=SEED_USER, k=10)`。
`...` 只出现在 ⚠️ 块**自己的行文**里（那里它是"等等"的意思，不是实参）。

另外它说"报错不会指向'你忘了填参数'"也是错的：`follower` 是**没有默认值的 keyword-only
参数**，`mq.hybrid(..., order=…)` 当场报的就是
`TypeError: … missing 1 required keyword-only argument: 'follower'`。

**裁定：这一条整条删掉**（它描述的是某个更早的稿子，不是计划里的样例）。
它属于"主控自查块本身未经实测"这一类——与 G116 现象一（`tests/conftest.py` 不是新建、
`def f(): """doc"""` 不是语法错误）同一个性质。

### 现象七：⚠️ 块第三条的补法（"读数两两不同"）**能被一个塞顺序名的实现过掉**

⚠️ 块第三条已经指出"三种顺序结果相同"对忽略 `order` 的实现恒真，并要求补
"三种顺序的读数**两两不同**"。**前半对，补法不够**：

```python
result.work["order"] = order          # 什么都不改，只把顺序名塞进读数
```

这样一个**完全忽略 `order`**的实现：三次调用走同一条路 ⇒ 结果相同 ✓、
三个 `work` 元组两两不同 ✓ —— 两条判据全绿，而它一次都没有选过路。

**裁定：断**每一路四个读数的**具体值**（`EXPECTED_WORK`），"两两不同"只是它的推论。
每一格都能被一个独立的错误实现打破（图先退回全表扫 / 关系先忘了走索引 /
向量先只走前 k 名 / `planning_rows` 与 `relational_rows` 互换 / 向量先少打几分）。
另外 `WORK_KEYS` 写在一处并在 `HybridResult` 里定口径："多一个少一个都算改口径"。

**自查块其余两条经实测成立**：`out_neighbors` 确实返回 `EntityKey`（docstring 明写、
实测 `[EntityKey(kind='user', …)]`）；"改代价常数要断两个具体值"确实必要——
而且实测还多一层陷阱，见现象十。

## 三、计划没写、不写就落不下去的三处

### 现象八：`m` 只有"数出来"才有，而选路又需要它——那一次枚举必须**复用**

spec §7.3 的代价比较用 `m`（关系侧候选数）。**按列统计里没有"作者 ∈ 关注集合"这一维**
（`collect_relational` 采的是单列分布），所以 `m` **估不出来**，只能枚举一次。
而枚举一次就是 `relational_first` 那条路的取数——计划对"这一次枚举算什么"一个字都没写。

**裁定：`relational_first` 复用它**（`relational_rows` = 那一次、`planning_rows` = 0），
另外两条路要再读一遍自己的（`planning_rows` = 那一次）。两个数**分开报**，
于是"这次查询一共读了几行" = 两者之和；而**同一条路的总取数在"钉死 order"与
"auto 选中它"两种调法下必须相同**（多算一遍才是缺陷）。

判据：`test_the_pinned_order_does_no_extra_reading_than_auto`。
真数据上 `auto` 与钉死的 `relational_first` 都是 **243**。

### 现象九：`graph_first` 的"按作者取数"**在现有执行器里表达不出来**

图先那条路的第一步是"拿关注集合，取他们写的回答"。写成
`executor.execute(Compare("answer.author_id", "=", author))` 会退回**全表扫**：
`_bounds_of` 只做非负整数（文本没有"后继"，`<=` 的 `high = v+1` 对字符串不存在）。
于是"图先"与"关系先"读的是同一批行，**三种顺序的读数就分不开了**——
判据当场退化成恒真。

**裁定**：走存储层的 `scan_index`（它收**显式端点**），用 `author + "\x00"` 当上界——
`(kind, 保序值, src_id)` 的元组序下，它恰好是 `author` 的直接后继，
所以 `[author, author + "\x00")` **恰好**是"这一个作者的全部回答"。

实测（真数据）：图先读 **1128** 行、关系先读 **243** 行——两条路确实分开了。
顺带一个如实记下的读数：**图先在真数据上比关系先读得多**（40 个关注对象写的全部回答），
"图先更便宜"不是免费的假设。

### 现象十：代价算术会有**第二份权威**（spec §1.2 那条病的第 4 次）

线 4 的 `db.hybrid_costs` 已经有这条决策规则，在这里再写一遍就有两份权威——
而不一致时两边都"能跑"、只是选了不同的路。

**裁定：算术收进 `optimizer/cost.hybrid_score_costs` 一处**，`db.hybrid_costs` 改成转发
（公开名与既有用例一个都不动）；判据 `test_the_cost_rule_has_exactly_one_home`
断**逐字相等**（含翻转点），而不是"两边都能算出一个数"。

**顺带撞出一个陷阱**：`db.py` 是 `from sentidb.optimizer.cost import (… PRE_MS_PER_VEC)` 那种
写法——**照它抄，本节那条 `monkeypatch.setattr(cost, "PRE_MS_PER_VEC", …)` 一点作用都没有**
（常数改了、计划不变，而用例会以"断言失败"收场，看起来像红、其实什么都没测）。
新实现以 `optimizer_cost.PRE_MS_PER_VEC` 的**属性**方式读；变异体 **M20**
（把常数绑成字面量 `6.80e-3`）实测 **DEAD**，钉住了这件事。

## 四、真数据验收（`data/relational.db`，`scripts/measure_line5_task13_hybrid.py`）

执行基线：`data/` 以 `mode=ro` 打开，工作库在临时目录；装载 1433 条回答（含向量）
+ 4115 条关注边耗时 **163.4 s**；`verify()`：`ok=True fully_verified=True gaps=0`。

| 量 | 读数 | 口径 |
|---|---|---|
| 种子 | **`c329b6c208d187555c62c232a40ecf15`**（曹多鱼） | "候选最多"那个（与线 4 同一条规则）——**恰好就是计划里那个种子** |
| 关系侧候选 `m` | **214** | 与裸 SQL（另一个连接）**逐条相同** |
| 向量侧 `n_live` | **1433** | 活着的向量行（= 有正文的回答数） |
| 翻转点 `m*` | **231.8**（报出为 232） | `BRUTE/PRE × n_live` |
| 两种代价 | 关系先 **1.455 ms** / 向量先 **1.576 ms** | ⇒ `relational_first` |

**三条顺序的真库读数**（口径：一次 `_row_at` 算一次取数）：

| order | `graph_nodes` | `relational_rows` | `vector_scored` | `planning_rows` |
|---|---|---|---|---|
| `graph_first` | 41 | 1128 | 214 | 243 |
| `relational_first` | 41 | 243 | 214 | 0 |
| `vector_first` | 41 | 80 | 1433 | 243 |

三边结果相同（各 10 条）、读数两两不同、`auto` = `relational_first`（总取数 243 = 243）。

**计划原文那一格"要复现 `m = 214` / `m* = 232` / `n_live = 1433`"经实测逐字成立**，
但**理由不是"照着旧数量"**：`m` 是自研关系侧数出来并与裸 SQL 对拍的，
`m*` 是从 `cost.py` 的两个常数算出来的。计划正文那一格已就地补上口径
（含"那 6 条没有正文的回答不进行段：`HashingEmbedding` 对空正文给的是零向量，
而本实现拒收零向量"——脚本单独查过"这 6 条里有没有本次种子的候选"，实测 **0** 条，
所以与线 4 同口径）。

## 五、本 Task 的变异测量（`scripts/mutation_line5_task13_hybrid.py`）

**~~32~~ 29 条变异 + 3 条反向 canary**（编号 M01–M29、RC01–RC03），每条先用 `inspect.getsource`
找到自己的标记、并打印 `sentidb.__file__`（实测 `D:\thinking\数据库\src\sentidb\__init__.py`）。

第一轮（未关逃生者之前）的非常规读数**如实列在这里**——它们的价值比"全杀"高：

| | 读数 | 处置 |
|---|---|---|
| **M07**（向量先不筛赞同数） | **SURVIVED**（目标用例全绿，全量 `1976 passed`） | **夹具是等价的**：关注对象写的回答恰好全都达标，于是关注条件把范围条件挡住了。修法不是放宽判据，而是**把夹具补成能区分两者**（`i = 4` 改成关注对象写的、`voteup_count = 40` 的回答），并补一条夹具前提判据钉住它。代价：图先那条路多读一行（`relational_rows` 12 → 13）。**修完 M07 DEAD** |
| **M25**（查询侧的零向量不拦） | **SURVIVED**（全量 `1976 passed`） | 库里存零向量那一次由 `_cosine` 自己拦住了，于是"查询向量是零向量"那条分支**一次都没被问到**。补一句 `mq.hybrid(vector=[0.0, 0.0], …)`（`match="查询向量是"` 只有这一处）。**修完 M25 DEAD** |
| **M04**（图先退回全表扫） | **CANARY-FAILED** | 变异文本把 `for …:` 的冒号**吞进注释里**（`# MUTT13M04:`）⇒ 语法错误、变异体根本没被加载。锚点补回冒号。**修完 M04 DEAD** |

**M04 这一条是"`CANARY-FAILED` 永远当骨架错误看"的现场**：它要是被读成"杀不掉"，
结论会**正好相反**（会得出"判据没管住图先的取数"，而事实上本 Task 就有一条判据钉着它）。

**第二轮（关掉两个逃生者、补回 M04 的冒号之后）：29 杀 / 29，逃生者 0 条，
3/3 反向 canary 存活，`CANARY-FAILED` 0 条。每一条都被目标用例杀**（没有一条要靠
"全量里碰巧红"）。

第二轮还顺手量到一件事：**M07/M08/M09/M28 这四条的目标用例原来列的是
`…end_to_end…` 与 `…whole_query_agrees…`——而那两条走的是默认 `order="auto"`，
在这个夹具上 = `relational_first`，于是只动 `vector_first` 的变异体在它们眼里是隐形的**
（第一轮就是因此走到全量去的）。改列 `…the_three_orders_agree…` /
`…do_the_exact_designed_work[vector_first]` 之后，四条全部由目标用例杀。
**这本身是一个读数**：一条"端到端"判据只覆盖它**实际走的那条路**，
"另外两条路也对"由三种顺序那条判据（结果相同 + 读数各自等于设计值）负责。

| 变异 | 被哪条用例杀 |
|---|---|
| M01 auto 恒选关系先 | `…changing_a_cost_constant_changes_the_chosen_order` |
| M02 auto 恒选向量先 | `…the_pinned_order_does_no_extra_reading_than_auto` |
| M03 `order` 被丢掉（一律 auto） | `…the_three_orders_agree…` + `…do_the_exact_designed_work` |
| M04 图先退回全表扫 | `…do_the_exact_designed_work[graph_first]` |
| M05 关系先不筛作者 | `…relational_part_agrees_with_sqlite_oracle` |
| M06 范围端点写反（`>`→`>=`） | `…relational_part_without_a_follower…` |
| M07 向量先不筛赞同数 | `…the_three_orders_agree…` + `…do_the_exact_designed_work[vector_first]`（全量） |
| M08 向量先不筛作者 | 同上（全量） |
| M09 走满 k 个名次就停 | 同上 + `…no_followees_gives_an_empty_answer…`（全量） |
| M10 `vector_scored` 报查过的行数 | `…do_the_exact_designed_work[vector_first]` |
| M11 枚举记成 `planning_rows`（不去重） | `…do_the_exact_designed_work[relational_first]` + `…no_extra_reading…` |
| M12 余弦忘了归一化 | `…whole_query_agrees_with_the_oracle_row_by_row` |
| M13 查询向量不校验维度 | `…wrong_dimension_is_refused` |
| M14 `text`/`vector` 都给时静默取一个 | `…must_be_given_exactly_once` |
| M15 候选缺向量时静默跳过 | `…refuses_a_candidate_that_has_no_vector` |
| M16 零向量按 0 分算 | `…zero_vector_is_refused…` |
| M17 认不出的 `order` 静默退回 auto | `…bad_counts_and_orders_are_refused` |
| M18 `follower=None` 当成空关注集合 | `…without_the_relational_condition…` + `…empty_answer…` |
| M19 又收回 `content_ids=`（🔴 的判据） | `…takes_no_content_ids_bridge` |
| M20 代价常数在成本函数里绑成字面量 | `…changing_a_cost_constant…` |
| M21 翻转点手写 0.162（不跟常数走） | 同上 |
| M22 `db.hybrid_costs` 自己另算一份 | `…the_cost_rule_has_exactly_one_home` |
| M23 `_live_vectors` 恒返回 0 | `…changing_a_cost_constant…` + 两条 `…do_the_exact_designed_work` |
| M24 构造期不校验 `embedding=` | `…bad_embedding_object_is_refused_at_construction` |
| M25 查询侧零向量不拦 | `…zero_vector_is_refused…` |
| M26 `graph_first` 不要关注对象也不报错 | `…graph_first_needs_a_follower` |
| M27 候选打分按升序排 | `…whole_query_agrees_with_the_oracle…` |
| M28 向量先的名次按升序排 | 同上 + `…text_is_embedded_by_the_injected_model`（全量） |
| M29 `HYBRID_ORDERS` 漏掉 `graph_first` | `…the_three_orders_agree…` + `…do_the_exact_designed_work[graph_first]` |
| RC01/RC02/RC03 反向 canary（纯注释） | **必须存活**：3/3 存活，各跑全量 `1977 passed, 1 deselected` |

**两条"这条判据分工在哪"的证据读数**（`EVIDENCE`，用**线 4 自己的用例**
`tests/test_hybrid.py` 量同一个变异体）：

| 变异 | 线 4 那 12 条用例的读数 | 说明 |
|---|---|---|
| **M21**（翻转点手写 `0.162 × n_live`） | **一条都不红**（`12 passed`） | 线 4 的用例只断 `relational_ms` 与"小库/大库"的方向，**没有把 `crossover_rows` 断到小数**——"翻转点必须从常数算出来"这件事只有本 Task 那条 `pytest.approx` 管得住 |
| **M22**（`db.hybrid_costs` 自己另算一份） | 也有红（`2 failed, 10 passed`） | 它直接断 `hybrid_costs` 的返回值，所以**分家**它看得见；而"两侧共用一处算术"这件事要两边一起看才完整 |


## 六、第一轮的两个逃生者说明了什么

两条都不是"用例写得松"，而是**夹具/分支覆盖的缺口**，而且形状不同：

* **M07 是"夹具让两个条件互为冗余"**：`vector_first` 那条路上，"作者 ∈ 关注集合"与
  "赞同数 > 100"在这个夹具上**恰好等价**（关注对象写的 12 条全都达标）。这与 G116
  那处"M16 被另一处冗余守卫挡住"是同一个形状——**一个错误实现活得下来，是因为
  另一个正确的条件替它兜住了底**。修法是让夹具里真的存在"两个条件不一致"的行。
* **M25 是"分支没有判据"**：`_query_vector` 里的零向量那一条，被 `_cosine` 里
  另一条零向量判据**顺带**挡了一次——于是它自己那条分支从来没被单独走到。
  这与本仓库那条规矩"没被调用的代码要有直接用例"是同一件事的**反面**：
  分支被调用了，但**成立的输入**没被造出来。

## 推论给 Task 14

1. **迁移的"向量侧"要处理空正文**：`HashingEmbedding`（以及任何按词法建向量的实现）
   对空文本给的是**零向量**，而本实现拒收零向量（"没有方向"与"与所有东西都不像"
   是两件事）。要么给这类实体一条占位向量并说明，要么让它们没有向量投影——
   **两条都要显式选一条**，别让它表现成"这条回答不在结果里"。
2. **`verify()` 是迁移的验收位，不是"顺手跑一下"**：真库装载之后它必须是
   `ok + fully_verified + gaps=0`（本次实测就是），否则迁移出来的库在 I-MODEL 上就是坏的。
3. **代价算术只有一处**（现象十）：Task 14 若要报 `m*`，调 `cost.hybrid_score_costs`，
   别在报告脚本里再写一遍 `0.162 × n_live`。
4. **凡"夹具前提"都要单独断一条**（现象五）：判据的前提不可观测时，
   那条判据量的是夹具、不是被测代码。

---

**G119 —— Task 14：🔴 块的裁定成立（改动确实很大），但它自己漏了三处；而它补的"判据 1"读错了口径，第一遍装载永远看不见。**

（2026-09-30，Task 14 实施时写下。**编号从 G119 起**。）

## 现象一：🔴 块的映射表逐条核对——**全部命中**

| 🔴 块写的 | 实测 |
|---|---|
| `loader.py` 总行数 336 | **336**（改之前） |
| `store.execute`/`executemany` **12 处**：L102/133/151/165/203/217/238/255/287/299/302/308 | **12 处，行号逐条对上** |
| 含 `INSERT`/`SELECT`/`PRAGMA` 的字符串 **27 处** | 27 |
| `MultiModelStore` 没有 `foreign_key_check` 的等价物 | 成立（对应物是 `verify()`，读数是 `gaps`） |

**裁定"拆两半、只换写入那一半"成立**，且比它说的更重：那 12 处里有一半不是"写一行"，
是**建表顺序与提交语义**（`INSERT OR IGNORE` 再 `ON CONFLICT DO UPDATE` 的两段式用户合并、
`contents` 的 `SELECT`→`INSERT`、`with store.transaction()` 的全成或全不成）。

## 现象二：🔴 块没说的一件事——**SQL 那一半不能删**，因为"旧用例搬不过去"只是它的一半理由

🔴 块说"旧 `foreign_key_violations` 那几条用例不能直接搬——要按 `verify()` 的形状重写"。
**这句话是对的，但它漏了下半句**：`tests/test_relational_loader.py`（14 条）里有 **5 条**
钉的不是"悬空边会不会被报出来"，而是 **SQL 介质本身的读数**：

* `PRAGMA foreign_key_check` 返回的**四元组** `("follows", 2, "users", 0)`（表、rowid、被引用表、第几条外键）；
* 用**半开的裸 `sqlite3` 连接**（`PRAGMA foreign_keys` 默认关）塞一条孤儿边进去——这是"悬空行从哪来"的现场；
* `RelationalStore.execute("SELECT …")` 直接读列。

`verify()` 给出的是 `gaps`（实体 × 缺哪个投影），**形状不同**，这 5 条**没有可搬的地方**。
而计划同时钉着"既有用例**一条不删不放宽**"。
**两条硬规矩取交集** ⇒ 唯一做法是：**新增**多模型写入那一半（`load_all_multimodel`），
SQL 那一半**原样留着**、在 `load_all()` 里按 store 类型分派、在 docstring 里标明"另一条写入路径"。
四条迁移判据**全部量在新路径上**。

> **对后续 Task 的推论**：凡"把 X 换成 Y"的裁定，都要先问一句"钉着 X 的那些用例搬到 Y 上
> 还成立吗"——`verify()` 与 `PRAGMA` 的差别不是强弱，是**形状**（🔴 块自己已经写了这一点，
> 只是没推到"所以那一半删不掉"）。

## 现象三：**判据 1 的读数选错了口径，而错的那一个在第一遍装载时恰好是对的**

🔴 块补的判据 1 是"迁移后**七张表的行数**与 `data/relational.db` 逐表相同"。
第一版实现用的是 `MultiModelStore.rows_in(kind)`——**它不是行数，是行号空间**（docstring 里写着
"含已墓碑的行"）。`put` 的"同一个身份写第二遍是**换掉**"是"追加新行 + 给旧行记墓碑"，所以：

| | 第一遍装载 | 第二遍装载（幂等） |
|---|---|---|
| `rows_in("user")` | 5 | **10**（真值仍是 5） |
| `len(all_rows("user"))` | 5 | 5 |

**抓住它的是"幂等"那条用例**（`test_the_migration_is_idempotent_and_replaces_instead_of_appending`）：
它报 `users: 5 != 10`。**这一条是本线的第 19 次"判据本身是错的"**，形状与前面 18 次都不同——
不是"错实现也能过"，而是**读数选错了量**，而且**错的那个量在只跑一遍的验收里永远是对的**
（所以"迁移跑一次、看行数"这种验收方式**结构性地看不见它**）。
裁定：判据用 `len(all_rows(kind))`（事实来源、跳过墓碑）。

> **对后续 Task 的推论**：凡"行数"这类基础读数，**先问它数的是哪个空间**
> （行号空间 / 活行 / 提交过的行）——三个空间在**第一次装载**时全都相等，
> 差别只在"同一个身份被写第二遍"之后。而 §4.3 恰恰规定第二遍必须发生。

## 现象四：**七张表里有两张不是一个"表"，判据原文没定这个口径**

* `follows`：`identity.HAS_ROW` **不含** `follow`（它只有图投影）⇒ 它没有行段，
  读数只能是 `edge_count("follow")`，写入只能是 `put_edge("follow", src, dst)`
  （边的身份是**复合键** `(follower, followee)`，不是 `follows` 表的 rowid）。
* `contents`：`identity._Kind` 里**没有这个实体** ⇒ 它写不进 `put()`（`EntityKey("content", …)`
  当场报"没有这种实体"）。而它在 SQL 路径里本来就是一个 `SELECT`（`_load_contents`）
  ⇒ **它从来就是派生的**。新的读数是 `contents_rows()`，并且它**照样有判据**：
  与 oracle 逐行对拍（不是只数行数）。

裁定：判据 1/3 的口径写死为"**五张行段表逐行 + `follows` 数边 + `contents` 派生的逐行**"。

## 现象五：计划一个字没写"向量从哪来"，而 `put` 对可向量化的 kind **缺向量即报错**

spec §4.3 的"一次提交 = 一个实体及其**全部**投影"在 `put` 里是硬的：
`VECTORIZABLE` 的 kind（`identity`：question/answer/article/pin）**没给 `vector=` 直接报错**；
而 `user` 不在里面、给了向量**也**报错。而真数据（`data/relational.db`）里**没有向量列**。
所以迁移必须自带 embedding：实测用 `HashingEmbedding(128)`（与 Task 13 的真库脚本同源，
两边的 `n_live` 才有可比性）。**照计划原文"每条实体 `put(key, row=…, vector=…)`"抄会在第一行就崩。**

## 现象六：真库尺度的迁移与 §4.3 的提交语义**不相容**（读数，不是推断）

实测（200 次连续调用取平均）：

| 操作 | 单次代价 |
|---|---|
| `put`（行 + 向量，含一次 `commit.json` 的 `os.fsync`） | **31.3 ms** |
| `put_edge`（边 + 节点号，含一次提交） | **21.5 ms** |

真库有 ~~7455~~ **7410** 条实体（3690+1398+1439+331+552）与 4115 条边 ⇒ **下界约 5.3 分钟**；
**实测端到端 431.6 秒（7.2 分钟）**（`scripts/migrate_line5_task14.py`，末行
`四条判据全过：True`）。**原因不是"代码慢"，是 §4.3 本身**：每一次 `put` 都是一次提交点替换 +
`fsync`；另加 **`put_edge` 是 O(边数 × 节点数)**——`_append_bytes` 每追加一次就把节点映射的
缓存置空（`if name == NODE_FILE: self._nodes = None`），而 `_node_for` 先调 `node_of` 读整张映射表
⇒ 4115 条边要反复重解析一张长到 8000 行的文件。
**推论**：真库全量的迁移读数**不该进默认测试**（会把套件从 117 秒推到 7 分钟以上）。
默认套件只跑**夹具尺度**的四条判据（同一批断言、6 条用例、1.6 秒），
真库那一条由 `scripts/migrate_line5_task14.py` 承担，报告里如实标注实跑耗时。

## 现象七：**夹具四条判据全绿的时候，真库尺度红着**——抓到一个真 bug

`_mm_users` 的第一版对列表投影只搬了 `url_token` 与 `name`，**漏了 `headline`**，
而 `headline` 恰好是**只在列表页出现**的那一列。实测后果：真库 3690 个用户里
**3 个**用户行的 `headline` 从 `'人文社科视角解读音乐'` 这类值变成 `NULL`，
**而七张表的行数一个不差**（G6 那一类：行数对、值错）。

* **夹具看不见**：夹具的列表项是 `{"id": "u2", "name": "被关注的人"}`，本来就没有 `headline`。
* **真库对拍抓到了**：判据 3 报 `(…, None, …)` 对 `(…, '人文社科视角解读音乐', …)`。
* **处置两条**：修实现（补 `headline=`）**并**修夹具（列表项补一个 `headline`、单独断一条），
  另加变异 `M07`（把那行删掉）——实测由
  `test_the_migration_is_row_identical_…` 与 `test_the_two_write_paths_produce_row_identical_tables` 杀掉。

**推论**：夹具尺度与真库尺度**缺一不可**，而且方向是**双向**的——
夹具抓到了真库尺度看不见的错（现象三：`rows_in` 含墓碑，只在"写第二遍"时现形），
真库抓到了夹具看不见的错（现象七）。**只跑一个尺度都会漏。**

## 现象八：对拍脚本自己也会错——**按下标对齐量的是"两份声明的列序"**

第一版 `store_rows()` 按 `MM_SCHEMA` 的列序出元组，而 oracle 按 `PRAGMA table_info` 的列序。
两份声明的列序**本来就不一样**（`answers` 的 `author_id` / `question_id` 正好是反的），
于是真库尺度报出一批"值不同"，逐条看过去**全是同一个值换了个位置**。
**对拍必须先按列名对齐**——否则量的是"两份声明一不一样"，不是"数据一不一样"。
（与现象三同源：**先问"这个读数量的到底是哪个量"**。）

## 现象九：变异测量的两个非常规读数（如实留着）

| 变异 | 第一轮 | 处置 |
|---|---|---|
| `M03` `contents_rows` 丢掉『正文非空』的过滤 | **SURVIVED**（全量 `1983 passed`） | 夹具里三条正文列**全是非空的** ⇒ 等价变异。**修夹具**（补一条正文为空串的回答），之后被杀 |
| `M06` 问题行无条件覆盖 | **CANARY-FAILED** | 变异文本自己不配对括号 ⇒ **变异体根本没加载**。**当骨架错误看**（读成"杀不掉"会得出正好相反的结论）。修好文本后被杀 |

最终读数：**7 个变异全 DEAD，反向 canary `RC01` 存活**（锚点 `--check` 8/8 OK）。
**本轮没有遇到"别的变异体挂在树上"**：接手时 `git status` 只有 Task 13 的两处改动、
`git grep -n "MUTM" -- src/` 零命中。

## 本 Task 的实际交付（对照四条判据）

| 判据 | 夹具尺度（进默认全量） | 真库尺度（**已实跑**，431.6 秒） |
|---|---|---|
| 1 七张表行数逐表相同 | ✅ 手写期望值 | ✅ 3690/1398/1439/331/552/4115/2299 逐表一致 |
| 2 抽一条实体、各投影都在（`verify(key).ok` 且 `fully_verified`） | ✅ `answer:7`/`answer:8` + 整库 | ✅ `checked=11525`、`gaps=0`、`unverified=()` |
| 3 逐行相同（另一个引擎） | ✅ 与 SQL 那条写入路径产出的**真表**逐列对拍 + 派生 `contents` | ✅ 六张全部逐列相同（与 `data/relational.db` 裸 `SELECT` 对拍） |
| 4 **`put` 调用次数 == 实体数** | ✅ 12 == 12、`put_edge` 1 == 1 | ✅ **7410 == 7410**、4115 == 4115 |

**判据 4 的独立性**：调用次数在**实例上换掉绑定方法**数出来，不读载入器自己返回的
`counts["puts"]`（那是"实现自己说的"）——两条读数都断，且必须相等。
**"挂到旧段表上"的等价变异**（`load_all` 分派写反）会让 `put` 被调 **0** 次，
所以断言不能写成 `>= 0`；实测该变异由目标用例杀（`AttributeError`）。

**G120 —— Task 15：Step 2 的 handler 骨架**逐字照抄跑不起来**（四个名字/语义错，其中两个会 `ImportError`/`KeyError`、一个让 README 那条命令必然失败）；Step 2 一个字没提"子命令清单要同步**五处**"；`--content-ids` 那条判据的口径选错了；另外两处更早的"总数与自己的分解式/编号对不上"（7455→7410、32→29）。**

（2026-09-30，Task 15 实施时写下。**编号从 G120 起**。）

## 现象一：Step 2 的 handler 骨架**逐字照抄跑不起来**——四处，全是"看着对"

主控自查块与 Step 2 的样例里，**四个名字或语义是错的**。逐条实测：

| Step 2 原文 | 实测 | 后果 |
|---|---|---|
| `_make_embedding(args.embedding)` | `cli.py` 里**没有这个函数**；真名是 `_embedding(kind)`（`cli.py:194`） | `NameError`。**`cli.py:172` 那个行号是对的**（`_embedding_class` 的 docstring 里就写着 bge 要加载数百 MB 权重）——**结论对、证据里的名字是假的** |
| `choices=list(MM_HYBRID_ORDERS)` + "从 `multimodel` 导入" | `multimodel.py:262` 是 `HYBRID_ORDERS`；**没有** `MM_HYBRID_ORDERS` | `ImportError`（见现象一之二，真正的坑比名字更深） |
| `embedding = None if args.explain else _make_embedding(...)` | `MultiModelStore.explain` **第一步**就是 `self._query_vector(text, vector)`（`multimodel.py:2076`），它会校验查询向量 | `mm-hybrid --explain --query "这句话"` **必然**报"传了 text= 而这次打开库时没有给 embedding="。**Step 4 的 README 第 2 条命令正是这一条，照抄跑不起来** |
| `row['answer_id']` / `row.get('title','')` | 行段主键列是 `PK_COLUMN = "src_id"`；`DEFAULT_SCHEMA["answer"]` 里**没有 `answer_id`、也没有 `title`** | `KeyError`（`title` 那条不报错，恒打空串——更坏，因为它不响） |

**"`--explain` 不需要模型"这句话是从线 4 照抄过来的**：线 4 的 `explain_hybrid` 只算两种
代价，线 5 的 `explain` 会顺手校验一遍查询向量（"一份跑不起来的查询不该拿到一份计划"）。
**两条路的 `explain` 语义不同，而计划把它们当成同一件事。**

### 现象一之二：**照主控那句去导入，会静默改掉线 4 的行为**（比名字错更重）

`db.py:183` 与 `multimodel.py:262` **同名不同值**，而 `multimodel.py:259` 的注释明说
这是有意的（后者多一条 `graph_first`、两个名字都带 `_first` 后缀）。关键是：
**`cli.py:112` 已经从 `sentidb.db` 把线 4 那个 `HYBRID_ORDERS` 导进来了**（`p_hybrid`
的 `--order` 用的就是它）。所以 `from sentidb.multimodel import HYBRID_ORDERS` 会把
cli 模块里那个名字**静默覆盖** ⇒ `hybrid --order` 的可选值变成线 5 那四个。

**实测（不是推断）**：把那一行加进 `cli.py`（模块级，L154），然后跑**全量**：

```
1 failed, 1990 passed, 1 deselected in 121.64s (0:02:01)
```

**那 1 条就是本 Task 新加的那条判据**（`…the_two_order_choice_sets_come_from_their_own_modules`），
**既有 1983 条一条都没红**。旁证：`git grep -n '\-\-order' -- tests/test_hybrid.py
tests/test_cli.py` **零命中**——没有一条既有用例给 `hybrid` 传过 `--order`。
所以这个坏实现的结局不是"变红"，是**静默通过**。

**裁定**：用**限定名** `multimodel.HYBRID_ORDERS`（`from sentidb import multimodel`），
**不在 cli.py 里再定义一份 `MM_HYBRID_ORDERS`**——那正是原文自己警告的"第二份权威"。
并补一条判据把两份清单各归其主钉住：`p_mm` 的 `--order` 可选值 == `multimodel.HYBRID_ORDERS`、
`p_hybrid` 的 == `db.HYBRID_ORDERS`、且**两者不相等**。只断"mm-hybrid 有 graph_first"
是不够的，它对"把线 4 的选择一起改掉"的实现恒真。

> **对后续 Task 的推论**：**"从定义处 import"这条规矩要带上"import 成什么名字"**。
> 本仓库有两个同名不同值的常量（`HYBRID_ORDERS`），"从定义处取"是对的，
> 但**模块级的裸名字导入会撞名**——而撞名的后果是"另一条命令的可选值被换掉"，
> 既有用例一条都不管。凡"新增一个与既有常量同名的东西"，先 `git grep "^{名字} =" -- src/`
> 数一遍有几个定义点。

## 现象二：Step 2 **一个字没提**"子命令清单要同步**五处**"

`tests/test_cli.py:2444` 的 `test_the_subcommand_lists_agree_with_the_registry` 把子命令
清单钉在**四处**并且**从注册表算那个数**：

1. `--help` 的子命令表（注册表本身）；
2. `main()` 里手写的"可用：…"提示（`cli.py:2607`）；
3. 模块 docstring 的分档说明与那句"**N 个子命令**"（`cli.py:3`，原文是"十七个"）；
4. `epilog`（每条子命令都要在里面露过脸），以及 epilog 第一段那句"哪些子命令的参数表里
   没有 `--embedding`"（**按参数表算出来再比对**，所以 `mm-hybrid` 因为有 `--embedding`
   自动不进这一档，不用改）。

**注册一条新子命令，这四处不同步，结局只有"既有用例变红"一条路**——而本 Task 的纪律是
"既有用例一条不改仍全绿"。计划原文对这件事**一个字都没有**（对照 G117 第 6 条：
`relational/planner.py` 不在改动面里、`db.py` 的调用点一处没提，同一个形状）。

**裁定**：把第五处（`tests/test_cli.py:2465` 那个手写期望集合）**加一个名字**
——这是**收紧**不是放宽（集合相等断言，多要求一个名字），既有 1983 条一条没删没放宽。
四处一起改：注册表 + `main()` 提示 + docstring（"十七个"→"十八个"）+ epilog。

**实测读数**：改完之后 `tests/test_cli.py tests/test_hybrid.py tests/test_multimodel_query.py`
= **189 passed**；全量 = **1991 passed, 1 deselected**（基线 1983 + 本 Task 新增 8 条）：

```
1991 passed, 1 deselected in 123.80s (0:02:03)
```

> **对后续 Task 的推论**：**"注册一条子命令"不是一处改动，是五处**。这类"同一个事实有
> 多份转述、漏改任何一处都不报错"的东西本仓库已经栽过多次（F17 推论③）——而
> `test_the_subcommand_lists_agree_with_the_registry` 正是为此写的，所以**加子命令的人
> 一定会撞上它**，计划里该有一句话提醒，否则实施者会以为"用例坏了"而去放宽它。

## 现象三：`--content-ids` 那条判据的**口径选错了**——断的是"散文里没有这个词"

Step 2 原文：

> 下面第一条用例断言的是 `--content-ids` 这个词**不在** `--help` 的文本里。

**实测不成立**（第一版就是这么红的）：help 里**正当地**写着"线 4 要 `--data-dir` +
`--db` 两个库加一座 `--content-ids` 桥，这里只有 `--store` 一个多模型库……
**没有桥要有人维护**"——这句话是这条命令全部价值的一部分（它把"为什么参数少一半"
说清楚），而 `assert "--content-ids" not in p_mm.format_help()` 会因为**散文里出现这个词**
而红。**这个断言一个"把桥的事写进说明书"的实现也会判红，而它红得毫无道理。**

**裁定**：断**两样**，都指向"它不是这条路的一个选项"：
* **元信息**：`"--content-ids" not in {action.option_strings for action in p_mm._actions}`；
* **行为**：把这座桥的参数敲上去，argparse **当场拒收**（退出码 2）。
  只断元信息的话，一个"选项注册在别处"的实现能过。

同时照原文断线 4 的 `p_hybrid` 里**有**它（否则"把两条子命令都删掉"的实现恒真）。

> **对后续 Task 的推论**：**"某个词不在输出里"是一个很容易选错口径的判据**——
> 输出里往往有**散文**在解释这件事。判据要断的是"**它是一个选项 / 一条记录 / 一次调用**"，
> 不是"这个词没出现过"。本仓库第 19 次"判据本身是错的"（G119 现象三）是"读数选错了量"，
> 这一次是"**读数选错了空间**"（散文 vs 参数表）——同一个毛病的两个面。

## 现象四：Step 3 引用的那条 `git grep` 命令**产不出它自己写的那份清单**

Step 3 原文：

> **这两个文件名是实测的**……`git grep -ln "content-ids" -- tests/` 给出的是
> `test_cli.py` / `test_hybrid.py` / `test_multimodel_query.py`

**实测**：

```
$ git grep -ln "content-ids" -- tests/
tests/test_cli.py
$ git grep -l "content_ids" -- tests/
tests/test_cli.py
tests/test_hybrid.py
tests/test_multimodel_query.py
```

**文件清单是对的，命令是错的**：要 **下划线** `content_ids` 才给出那三个文件
（`content-ids` 是 CLI 的那个**参数名**，只在 `test_cli.py` 里出现）。
也就是说：**结论对、证据是假的**——而这份清单正是 Step 3"不许放宽既有用例"那条裁定的
唯一依据，读的人按原命令复核会得到 1 个文件，从而以为另外两个文件不存在。

**裁定**：命令按实测写成 `git grep -l "content_ids" -- tests/`（已在 Step 3 就地改正）。

## 现象五：两处更早的"**总数与它自己的分解式 / 编号对不上**"（判据 6）

这两处不是 Task 15 引入的，是复核时逐条核出来的，一并就地改正：

| 位置 | 原文 | 实测 | 裁定 |
|---|---|---|---|
| 计划 G119 现象六 | "真库有 **7455** 条实体（3690+1398+1439+331+552）" | `3690+1398+1439+331+552 = **7410**`；另跑 `SELECT COUNT(*)` 五张表独立复核仍是 **7410**、`follows` 4115 | 括号里的分解式与它前面的总数**对不上**。**7410 有独立读数支撑**（G119 判据 4 在实例上换掉绑定方法数 `put` 调用次数，且必须与载入器自报的 `counts["puts"]` 相等）；**7455 无口径、来路不明**。改成 7410 |
| 计划 G118 第五节标题 | "**32** 条变异 + 3 条反向 canary（编号 M01–M29、RC01–RC03）" | `M01–M29` = **29** 条；同一标题下 L9102 自称"第二轮：**29 杀 / 29**"。两个独立读数自洽：**编号区间 + 杀数** | 32 很可能是第一轮那个**已作废的分母**（第一轮有 2 条 SURVIVED + 1 条 CANARY-FAILED）。改成 **29** |

**7455 还有四个副本没改**（不在 Task 15 的改动面里，如实列在这里，留给合并前那一轮；
`specs/2026-09-29-sentidb-multimodel-architecture.md:322` 与 `:330`（§4.6 的实测块与
"7455 次 fsync"）、`reports/course_report.md:1030`、`tests/test_oracle.py:216` 的注释。

> **对后续 Task 的推论**：**凡"总数"，先看它同一段里有没有分解式或编号区间，
> 再把两边算一遍**。判据 6 说的是"数字要连口径一起读"，这里补一半：
> **数字自带的口径（分解式、编号区间、自称的杀数）也是最便宜的交叉核对**——
> 这次两处都是"总数与自己的口径对不上"，而**同一条目里另一处写的是对的那个数**。

## 现象六：本 Task **没做完**的部分（如实列，不粉饰）

时间边界到点，下面这些**没做**，不声称做完了：

1. **Step 3（旧路退役：只加牌子）没做**——`db.SentiDB.hybrid_query` / `explain_hybrid`
   的 docstring 一个字没加、`hybrid` 子命令的 help 末尾也没加"（线 4；新查询见 mm-hybrid）"。
   **这两个方法名也还没核**（计划 Step 3 写的 `db.SentiDB.hybrid_query` / `explain_hybrid`
   是否真是这两个名字，未实测）。
2. **Step 4 没做**：`scripts/make_mm_demo.py` 没建、**README 那三条命令一条都没实跑**
   （⇒ README 里没有本 Task 的任何输出）、`reports/course_report.md` §11 没写。
   **注意现象一已经证明 README 第 2 条命令（`--explain`）照原文写会失败**，
   所以"没跑"同时也意味着"那条命令的写法还没被验证过"。
3. **`load_all_multimodel` 没传 `embedding_name=`**（主控复核 Step 1 时指出的洞）：
   生产上唯一的写入方不记模型名 ⇒ `embedding_recorded` 恒为 `None` ⇒ Step 1 那条开库校验
   **在真库上永远不会触发**。夹具里手工 `create(embedding_name=…)` 那三条用例，
   验的是一个**生产上用不到的闸**。**改法**：`loader.py` 建库那一处传
   `embedding_name=type(embedding).__name__ if embedding is not None else None`，
   并补一条"**走 `load_all_multimodel` 建出来的库**重新打开时 `embedding_recorded ==
   "HashingEmbedding"`"的判据（只测手工路是**不够的**——它对"生产写入方永远不记"的实现恒真）。
4. **变异测量跑了哪几条就报哪几条**：Step 1 的 M01–M03 全 DEAD + RC01 存活；
   Step 2 的 M04/M05/M06/M07 全 DEAD + RC02 存活（M07 另跑全量复验 =
   `1 failed, 1990 passed`，那 1 条就是新加的判据）。
   **未测**：`--verify` 那条路、`--order` 的逐值、`row['body_text']` 的变异。
5. **`spec` §4.7 没写**（主控让我把"没记录就一个字都不写"那条裁定补进去，理由见下）：
   `create()` 只在 `embedding_name is not None` 时才写 `payload["embedding"]`，
   **不写 `{"name": null}`**——否则"老库"与"记过、但记的是空"在盘上长得一模一样，
   而这两种情形要分开读。这条裁定**已在实现里**（`multimodel.py` 的 `create`），
   只是没落到 spec 正文。

## 本 Task 的实际交付（到时间边界为止）

| 判据 | 读数 |
|---|---|
| `MultiModelStore` 有生产调用方 | `git grep -n "MultiModelStore" -- src/sentidb/cli.py` **非空**（`_cmd_mm_hybrid` 里） |
| 那条路径上没有 content-id 桥 | `--content-ids` **不在** `p_mm` 的选项集合里，且敲上去 argparse 返回 **2**；同时 `p_hybrid` 里**有**它 |
| 新用例 | `tests/test_mm_facade.py` **8 passed**（Step 1 三条 + Step 2 五条） |
| 全量 | **1991 passed, 1 deselected**（基线 1983 + 本 Task 新增 8 条；M07 复验那次全量是 `1 failed, 1990 passed`，那 1 条失败就是变异体，已还原） |
| 提交 | Step 1 `5a4ffc2`、Step 2 `dc1e11e`（本 Task 记录与就地改正另一次提交） |
| **Step 3 / Step 4** | **没做**（见现象六） |

**G121 —— Task 15 Step 3/4：三处"结论对、坐标/前提假"（Step 3 的判据点了一个**不存在**的用例名；Step 4 的"`--explain` 必须给 `--embedding`"被实测推翻；`--keep data/…` 被脚本自己的护栏拒收），加上一个**装上门面才看得见**的口径缺口（真库 128 维 vs CLI hash 512 维 ⇒ `mm-hybrid` 查真库**退出码 1**）；另外 `load_all_multimodel` 建库那一处的洞已修，Task 17 交接里两条"我以为是 A、实测是 B"也一并记在这里。**

（2026-10-01，Task 15 Step 3/4 实施时写下。**编号接着 G120 往下编**。）

## 现象一：Step 3 的判据引的用例名**全仓库不存在**（结论对、名字假——本 Task 第三次）

Step 3 原文用一条用例当判据：

> `test_the_old_hybrid_command_still_works_and_still_needs_the_bridge`：……

**实测**：

```
$ git grep -n "test_the_old_hybrid_command_still_works" -- tests/
（0 行）
```

**而它括号里写的那两个文件名反而是实测的**。所以这条的形状与 G120 现象四**一模一样**：
**结论对、证据里的名字是假的**。真正的兜底是那两个文件里既有的调用方用例。

**裁定**：判据改写成"`python -m pytest tests/test_cli.py tests/test_hybrid.py -q` 全绿"
（本轮连同 `tests/test_mm_facade.py` 实测 **160 passed**），已在 Step 3 就地改正。

> **对后续 Task 的推论**：**凡判据里点了某个东西的名字（用例名、函数名、文件名），
> 就把核对它的那条命令紧挨着写下来。** 本 Task 三次"名字假"（G120 现象一的 `_make_embedding`
> / `MM_HYBRID_ORDERS`、现象四的 grep 命令、这一次的用例名）都是同一个成因：
> **名字是照着记忆写的，命令是照着实测跑的**——而记忆从不报错。

## 现象二：Step 4 说"`--explain` 那条 README 命令必须给 `--embedding`"——**实测推翻了它**

派单与计划 Step 4 都写着：那条命令"原文是错的，照抄跑不起来"，理由是
"`MultiModelStore.explain` 第一步就校验查询向量"。**实测**（命令逐字照抄计划 Step 4）：

```
$ python -m sentidb.cli mm-hybrid --store data/mm_demo --follower u1 \
    --min-voteup 100 --query "这句话" -k 3 --explain
# 库记录: embedding=HashingEmbedding
计划：order=vector_first（请求 auto）
关系侧候选：m = 3 条；向量库存活 n_live = 9
代价：关系先 0.020 ms（3 行 × pre 内核）；向量先 0.010 ms（9 行 × post 内核）；翻转点 m* = 1 行
理由：……选向量先
[exit code: 0]
```

**退出码 0、完整计划打出来了。** 原因：`--embedding` **有默认值**
（`add_argument("--embedding", choices=["hash","bge"], default="hash")`），
而 Step 2 的骨架已按 G120 现象一改成**无条件**取模型
（`embedding = _embedding(args.embedding)`）。

那句话**有一半是真的**："`--explain` 也要模型"成立（`explain` 第一步确实
`self._query_vector(text, vector)`）；假的是**"命令上必须敲 `--embedding`"**——
它由默认值满足。**真正跑不起来的是 Step 2 骨架的原文那一版**
（`None if args.explain else …`），而那一版早已改正（G120 现象一）。

**裁定**：README 里这条命令**不给** `--embedding`（加了反而与"原样实跑"冲突），
改为在 README 里把这件事写清楚；计划 Step 4 已就地改正。

> **对后续 Task 的推论**：**"某个参数是必需的"是一句可核对的话——去看 `required=` 与
> `default=`，不要从骨架代码体里推。** 这一次的成因是**从"骨架里那句 `None if args.explain`"
> 外推到了"用户必须敲这个参数"**：前者是**一段代码的错**，后者是**一条命令的性质**，
> 两者之间隔着一个默认值。

## 现象三：Step 3 的两个方法名与那条 `git grep` **都属实**（核过了，记在这里免得下次再核）

G120 现象六自己写着"这两个方法名也还没核"。**核完的结论是：两个都对。**

| Step 3 的说法 | 实测 | 判定 |
|---|---|---|
| `db.SentiDB.hybrid_query` / `explain_hybrid` | `db.py:1519` `def hybrid_query`、`db.py:1494` `def explain_hybrid`，都是 `SentiDB` 的方法 | **属实** |
| `git grep -l "content_ids" -- tests/` 给出三个文件 | `test_cli.py` / `test_hybrid.py` / `test_multimodel_query.py`（与原清单**逐字相同**） | **属实**（G120 现象四已把命令从 `content-ids` 改正过来） |
| 旧路一行没删 ⇒ 调用方数量没减少 | `content_ids`：`test_cli.py` 3 / `test_hybrid.py` 4；`hybrid_query\|explain_hybrid`：`cli.py` 11 / `db.py` 9 / `multimodel.py` 3 / `optimizer/cost.py` 1（**改前 = 改后**）；`hybrid --help` 里**仍有** `--content-ids` | **属实** |

**顺带一条**：**未改正**的那条命令 `git grep -l "content-ids" -- tests/` 现在给 **2** 个文件
（`test_cli.py` + Step 2 新增的 `test_mm_facade.py`）——它依旧**产不出**原文那份清单
（Step 2 新加的用例里有一句 `assert … in _option_strings(_sub("hybrid"))`，把那个词带进来了）。
**所以 G120 现象四的裁定到今天仍然是对的，而且更容易被误读**：按原命令复核的人会看到
两个文件，其中一个是新加的。

## 现象四：`mm-hybrid` 查**真库**跑不通——hash 的维度被两处各定了一次，而模型名那道闸对维度是**瞎的**

**实测**（真库是本轮用 `migrate_line5_task14.py --keep build/mm_real` 真迁出来的，381.3 秒）：

```
$ python -m sentidb.cli mm-hybrid --store build/mm_real/mm \
    --follower c329b6c208d187555c62c232a40ecf15 --min-voteup 100 --query "地震" -k 3
# 库记录: embedding=HashingEmbedding
错误：查询向量有 512 维，而这个库的向量空间是 128 维（第一条向量定的，spec §5.1）——两套维度算出来的分是错的而不报错
[exit code: 1]
```

三方维度对不上，**各有出处**：

| 谁 | 维度 | 出处 |
|---|---|---|
| 生产迁移建出来的真库 | **128** | `scripts/migrate_line5_task14.py` 的 `HashingEmbedding(128)`（Task 14 口径）；`build/mm_real/mm/commit.json` 的 `vector_dim = 128`（实测） |
| CLI 的 `--embedding hash` | **512** | `src/sentidb/cli.py` 的 `HASH_DIM = 512`（原文引 L175；**Task 18 之后实测 L179**，见 G122） |
| Task 13 的 showcase | **128** | `scripts/measure_line5_task13_hybrid.py:54` `DIM = 128` |

**这一格比"两个默认值不一致"更深一层**：它**穿过了 Step 1 那道闸**。两边的类名都是
`HashingEmbedding` ⇒ **模型名校验放行**；真正拦住它的是**另一个**检查
（`_check_vector_dim`）。也就是说：**Step 1 记的是"是谁建的"（名字），没记"向量空间多大"
（维度），所以那道闸对这一格是瞎的。** 而"同维度、不同模型"与"同模型、不同维度"是
**同一类错的两半**——前者 Step 1 挡住了，后者漏了。

**修法（建议裁定；**已在 Task 18 实现**：`babe574`（判据 1）+ `f2c6e1e`（判据 2），见 G122）——第三条路，一个数都不用改**：

> **`HashingEmbedding` 的维度是"选择"，`BgeEmbedding` 的维度是"模型的事实"。**
> 所以 `--embedding hash` 应当**按库记录的那个 `vector_dim` 去建** hash 模型
> （`commit.json` 里本来就有这个数，**库是权威**），而 `--embedding bge` 的维度由模型定、
> 与库不符时**报错并说清两个数**。
>
> 判据两条：① 同一个库，不管它是 128 维还是 512 维建的，`mm-hybrid --embedding hash`
> **都能查**；② `--embedding bge` 维度不符时给一句带两个数的错。
> ⚠️ 实现时**别把模型名那道闸做丢**（打开时不传 embedding、事后直接赋值就会绕过它）
> ——`tests/test_mm_facade.py::test_mm_hybrid_refuses_the_wrong_model` 必须仍然绿。

**为什么不是另外两条路**（"把迁移改成 512" / "给 `--embedding` 加维度参数"）：那两条都要
**改一个已经记录在案的口径**（Task 13 的 `DIM = 128`、Task 14 的迁移口径、`cli.HASH_DIM = 512`）；
这一条**一个数都不用改**，只是让**查询侧去读库**——向量空间是**库的属性**，不是调用方的
默认值（spec §1.2 的"一个库一份身份"）。**已作为新 Task 承接：见 `## Task 18`。**

**与这条无关的读数照样成立**（别把它们一起作废）：四条迁移判据（行数 / 投影 / 逐行相同 /
`put` 次数）与 `m = 214`、`n_live = 1433`、`m* = 231.8`（Task 13 在真库上的读数，
`reports/p11_multimodel_experiments.md` §4.1）**全是计数**，与维度无关。

> **对后续 Task 的推论**：**"同一件事两份状态"这条病要问的是"这个量有几个写入方"。**
> 维度有两个写入方（建库那一次、以及 CLI 那个默认），而闸只认了其中一个（名字）。
> 判据要挑的是**那个没人管的写入方**，不是"再加一条断言"。

## 现象五：`--keep` 的路径**不能落在 `data/` 下**（派单里那条命令跑不起来）

**实测**：

```
$ python scripts/migrate_line5_task14.py --keep data/mm_real
工作目录不许落在 data/ 里
[exit code: 1]
```

护栏在 `scripts/migrate_line5_task14.py:108-109`。想"把真库留在盘上"只能用 `data/` 外面的
路径，**`build/` 在 `.gitignore:6`**，同样不污染仓库——README 与计划 Step 4 都写成
`--keep build/mm_real`。

> **对后续 Task 的推论**：**引用一个脚本的开关时，把它自己的前置校验一并读一遍。**
> "有这个开关"是真的，"这个路径会被接受"是另一件事。

## 现象六：**spec 自己引的行号也是未经实测的**（Task 17 Step 1 要核的那处）——已核实，且它推翻了一条交接结论

**行号实测**（`git grep -n`，逐条）：
> ### ⚠️ 这些行号**又漂了**（第四次）——而这一次**不重新编号**（2026-10-01，Task 17 实测）
>
> 漂移史（每一代都写着"已核"）：
>
> | 哪一代 | 引的坐标 | 结果 |
> |---|---|---|
> | spec 原引 | `L1388` / `L1542` | ✗ |
> | G121「已核」 | `L1425` / `L1579` | ✗ |
> | Task 18 之后 +17 | `L1641` / `L1717` / `L1741` / `L1787` | ✗ |
> | **Task 17 实测** | 再 **+56**（`_append_bytes` 与两处重置路径共六处）、**+73**（`node_of` / `_node_map`） | ✗ |
>
> **四次"已核"，四次都过期。** ⇒ **结论不是"再核一次"，是"别再引行号"**：
> **按名字找是对的，照行号找会读到别的行**（G125 第 2 条的原话，它用
> `git show b59c376^:src/sentidb/multimodel.py` 逐条比出来的）。
>
> 下面那些坐标**保留**（它们是"坐标会漂"这件事的证据），但**读的时候请按名字找**。


| 名字 | spec 原引 | 实测 | 判定 |
|---|---|---|---|
| `self._nodes = None` | L1388 / L1542 | **L1425 / L1579** | **原引是错的** |
| `_append_bytes` | （未引） | **L1410** | —— |
| `self._vector_ids = None` | （L1422，仅在 4.6.2 的⚠️块里） | **L1423 / L1578** | 基本对（L1422 是那个 `if` 的行号） |
| `_committed_vector_ids` | L1624-1644 | **L1624-1644**（Task 18 的插入之后 +17 ⇒ **L1641-1661**） | 对（**坐标会随插入漂移**，见 G122） |

**另一条被实测推翻的交接结论**：交接里说"`_vector_ids` 是**另一个决定**、先交三个读数再动"。
读数交上来了（`scripts/measure_line5_task17_node_map.py`；**本轮独立复跑，逐项相同**）：

```
   边数 N | 节点表 reads | 节点表 lines | 向量清单 reads
      25 |           50 |        1,225 |            0
      50 |          100 |        4,950 |            0
     100 |          200 |       19,900 |            0
     200 |          400 |       79,800 |            0
 实体 20 |            0 |            0 |           20
 实体 50 |            0 |            0 |           50
```

⇒ **`_vector_ids` 在装载路径上也是热的**（N 次 `put` ⇒ N 次整表重读）。机理：
`_append_vector`（L1709；**Task 18 之后实测 L1717**）在**追加之前**要读 `vector_live_rows()` 才知道"原来那一行"是谁，
而上一次追加已经把缓存清掉了。**它和 `_nodes` 是同一个病。**

**裁定（与交接的最终版一致，已写进 Task 17 Step 2）**：**两个缓存都按"一批之内只读一次"改**，
但**增量表对读侧的可见性不同**，而那一处不同是**正确性**——`_nodes` 的增量只服务分配
（同一身份一批内只分配一个节点号）；`_vector_ids` 的增量**必须对读侧可见**，否则同一身份
在一批里写两次时第二次找不到"原来那一行"、不记死它 ⇒ 提交后**两行活行，违反 I-MODEL**。
两条判据各钉一个（Task 17 Step 2 已写）。

**还有一处"同一节自己跟自己矛盾"，已当场报、当场改**：spec §4.6.2 曾经一边写着
"`_vector_ids` 是另一个决定、**不许**因为两个缓存长得一样就一起改"，一边在下面留着原来的
总裁定"**两个缓存都在一批之内只读一次**……新增的节点**/向量** id 先进一个内存里的增量表"。
报出来之后主控复量、把两处改成了一致。

> **对后续 Task 的推论**：**"引用一个坐标"（行号、用例名、开关名）与"引用一个结论"
> 是两件事，前者的失效方式恰好是"读的人以为已经核过了"。** 本条是同一个形状的**第四个**样本
> （前三个见现象一与 G120 现象一/现象四）。

## 现象七：`load_all_multimodel` 建库那一处（G120 现象六第 3 条）——洞与修法

**先纠一处主体错**：G120 与报告 §7 都写"`load_all_multimodel`（唯一的那个生产写入方）
**建库时**没传 `embedding_name=`"。**结论对、主体错**——`load_all_multimodel` **不建库**
（它一上来就是 `store.put(...)`）。建库的唯一入口是 **`create_multimodel_store`**
（`loader.py:393`），调用 `store.create(MM_SCHEMA, MM_INDEXES)` 那一行是 **`loader.py:426`**。
**没有第二条建库路径**（`git grep -n "create_multimodel_store\|\.create(" -- src/` 只有
loader.py 这三处，加上 `storage/engine.py:198`、`storage/migrate.py:546` 的
**`SegmentDirectory.create`**——那是段目录，与 `MultiModelStore` 不是一回事）。

**修法与读数**（提交 `5ade5c8`）：

* 建库那一处传 `type(embedding).__name__`，**只在调用方给了 embedding 时记**；
* `load_all_multimodel` 的 `embedding` 缺省**先取 `store` 自己声明的那个**——否则盘上记的
  名字与现算向量的模型可能不是同一个，而那句假话正是这道闸唯一的依据；
* 生产调用方（`scripts/migrate_line5_task14.py`）**在建库那一刻声明模型**，否则闸对它是死的。

**真库尺度上的前后读数**（这是"生产上真的记了"的唯一硬证据）：

```
修之前：build/mm_real/mm/schema.json 的顶层键 = ['columns', 'indexed']
修之后：build/mm_real/mm/schema.json 的顶层键 = ['columns', 'embedding', 'indexed']
        embedding = {'name': 'HashingEmbedding'}；重开 ⇒ embedding_recorded == 'HashingEmbedding'
```

**变异**：`M01`（那一处 `embedding_name=` 传成 `None`）**DEAD**——新用例红在
`embedding_recorded == None`，且打印过 `sentidb.__file__` 与
`inspect.getsource(create_multimodel_store)` 证明变异体真的被加载；`RC01`（同函数加一句
纯注释）**SURVIVED**。

> **对后续 Task 的推论**：**"唯一的写入方"这句话本身要先核一遍**——写规格的人把两个函数
> 记成了一个，而**照着那个名字去改会改到一个不建库的函数上、然后发现"怎么改都没用"**。
> 核它的命令是 `git grep -n "<那个函数名>" -- src/` 加上读一眼函数体第一句。

## 现象八：交接里"循环调 `put` 会撞哨兵"——**不成立**（实测）

交接（与派单）里写着：`put_many` **不能**写成"循环调 `put`"，因为"`put`/`put_edge` 各自在
结束时提交，**第一笔之后 `_pending` 就非空**，第二笔当场撞上『上一笔写事务还没结束』"。

**实测**（探针：3 次 `put` + 3 次 `put_edge`，数 `_write_commit` 被调了几次）：

```
put 之前 _pending = {}
第 1 次 put 之后 _pending = {}；提交点被写了 1 次
第 2 次 put 之后 _pending = {}；提交点被写了 2 次
第 3 次 put 之后 _pending = {}；提交点被写了 3 次
3 次 put_edge 之后 _pending = {}；提交点被写了 6 次
verify().ok = True
```

原因：`_commit_atomically()`（`multimodel.py:1442`）**自己就把 `_pending` 清掉了**。
**旁证更强**：生产载入器**现在就是**循环调 `put`（7410 次）与 `put_edge`（4115 次），
真库迁移四条判据全过（`put 7410 == 7410`、`put_edge 4115 == 4115`）。

**所以"循环调 `put`"真正的毛病是**：**N 笔提交**（那正是 Task 17 Step 3 第 3 条判据要杀的
东西），**不是**撞哨兵。哨兵仍然要守，但它拦的是**另一种写法**：`put_many` 里先
`self._begin()` 再调 `self.put(...)` ⇒ **第一次就撞**（`put` 自己也会 `_begin()`，
`multimodel.py:1397`；既有用例 `tests/test_unified_commit.py:989`，**一条不许放宽**）。

**裁定**：Task 17 Step 3 已按实测改正（理由是 N 笔提交；两条正当的路与那个反面写法都写进去了）。

> **对后续 Task 的推论**："**会被某个哨兵拦住**"是一句**可实测**的话——造一个最小的调用
> 序列量一下就行，别从"它应该在结束时提交"推。这次的成因是**把"提交"与"清空在飞状态"
> 当成了两件事**（实际是同一句 `_commit_atomically` 里的两行）。

## 本 Task 的实际交付（Step 3 / Step 4 这一次）

| 判据 | 读数 |
|---|---|
| Step 3：只加牌子、**一行代码不删** | `tests/test_cli.py` + `tests/test_hybrid.py` + `tests/test_mm_facade.py` = **160 passed**；`hybrid --help` 里**仍有** `--content-ids`；SQL 路径调用方计数**改前 = 改后**（`cli.py` 11 / `db.py` 9 / `multimodel.py` 3 / `cost.py` 1） |
| Step 4：README 实跑 | 小库四条命令 + 真库两条命令，**输出全部原样转录**（无一处"预期输出"）；`scripts/make_mm_demo.py` 建库实测 **0.68–0.80 秒**（冷启动第一次 1.67 秒） |
| Step 4：报告 | `reports/course_report.md` **§11**（含 §11.3 `--content-ids` 消失的证据、§11.5 那道闸的洞与修法、§11.6 "哪一条是错的"逐条核对、§11.7 真库那条路） |
| 生产写入方记模型名 | 真库 `schema.json`：`['columns','indexed']` ⇒ `['columns','embedding','indexed']`，`{'name': 'HashingEmbedding'}` |
| 变异 | `M01` **DEAD** + `RC01` **SURVIVED**（都证明过变异体真的被加载） |
| 全量 | **1992 passed, 1 deselected**（基线 1991 + 新增 1 条） |
| 提交 | ① `5ade5c8`（建库记模型名）② `f2f7304`（Step 3 牌子）③ `0cbfffe`（Step 4 README + 报告 §11）④ 本条目 + Task 17 正文改正 + Task 18 |
| **没做** | **Task 18 的实现**（本轮只写规格）；真库那条 CLI 命令**当时仍然跑不通**，如实写在 README 与 §11.7——**不是"没测"，是"测了、红着、原因写清了"**。**（G122：这一格已由 Task 18 修掉——命令现在退出码 0，见下）** |

---

**G122 —— Task 18 交付：hash 的维度按库记录的那个建（判据 1 + 判据 2 各一次提交）；同一轮里查出**四处与实测不符**（两处**坐标过期**、一处**口径冲突**、一处**把 API 侧的读数当成了 CLI 的预期**），外加**三条口径**（`## 完成标准` 与 Task 16 Step 7 的两处补写、贴真实数据的边界、"两处各定了一次"该精确到什么程度）。**

**现象一（本轮的主交付）：那个"两处各选了一次"的维度缺口，按"库是权威"关掉了。**

**实测**（真库 `build/mm_real/mm`，7410 实体 + 4115 边，**修前退出码 1**）：

```
# 库记录: embedding=HashingEmbedding
计划：order=relational_first（请求 auto）
关系侧候选：m = 214 条；向量库存活 n_live = 3720
代价：关系先 1.455 ms；向量先 4.092 ms；翻转点 m* = 602 行
0.4095	2071969958708487905	…
…（共 10 条）
```

| 判据 | 做法 | 读数 |
|---|---|---|
| ① 任何维度的库都查得动 | `--embedding hash` 按 `MultiModelStore.vector_space_dim`（**新补的公开只读口**，`multimodel.py:1621`）建模型 | 真库 **退出码 0**，`m = 214` / `n_live = 3720` / `m* = 602` / `relational_first`；**命令墙钟 0.66 ~ 0.67 s**（3 次） |
| ① 的用例 | `test_mm_hybrid_queries_a_library_of_any_hash_dim`，**参数化 128 与 512** | 两个维度各一条（`_load(dim=…)` 复用同一套夹具，既有口径一个字没改） |
| ② bge 不符时说清两个数 | `_mm_check_dim`（排在开库之前） | `test_the_bge_path_says_both_numbers_when_the_dim_does_not_match`，参数化"记了模型名 / 老库没记"两半 |
| 变异 | `scripts/mutation_line5_task18_dim.py`（7 + 2 RC） | **7 杀 / 7**，两条反向 canary 存活；全量 **1997 passed, 1 deselected**（Task 18 之前 1992；+5 条） |
| 提交 | `babe574`（判据 1）+ `f2c6e1e`（判据 2）+ `fe1ee88`（变异测量 + README/报告）+ 本条 | —— |

**判据 1 的两半为什么必须都在**（这一轮最值得抄走的一条）：变异测量把这句话变成了读数——

| 变异体 | `[128]` 那条用例 | `[512]` 那条用例 |
|---|---|---|
| M01 恒按 `cli.HASH_DIM`（512）建 | **FAILED** | passed |
| M02 库的维度读成常量 128 | passed | **FAILED** |

**只建一个维度的库，上面两个变异体里必有一个是恒真的**——而"把 `HASH_DIM` 改成 128"
正是 M02 那一行的下场：它不是修，是**把两处默认值碰巧调成一样**。

**另一条读数**：**M08**（打开时不传模型、事后赋值）被 Task 15 留下的**既有用例**
`test_mm_hybrid_refuses_the_wrong_model` 杀掉——"别把模型名那道闸做丢"这句话，
**一条已有用例就守得住**，不用新写。

**现象二（坐标过期，同一个形状在本线第 **五** 次出现）：加一个公开只读口，把 `multimodel.py` 里所有被引用的行号整体下移了 17 行。**

Task 18 Step 1 写着"`MultiModelStore` **有没有公开的维度读取口**——实测：**没有**"
（结论对）。处置是"补一个只读属性"（Step 1 允许，且**不许碰提交/追加那一片**——没碰）。
补的位置在 `_current_dim()` 上方，于是：

| 被谁引 | 原文引的坐标 | **Task 18 之后实测** |
|---|---|---|
| Task 17 Step 1（`_committed_vector_ids`） | `L1624-1644` | **L1641-1661**（+17） |
| Task 17 Step 2（`_append_vector`） | `L1709` | **L1717**（+17） |
| Task 18 Step 1（`_current_dim()`） | `multimodel.py:1622` | **L1637**（+17） |
| spec §4.6（`node_of` / `_node_map`） | `L1724` / `L1770` | **L1741** / **L1787**（+17） |
| spec §4.6（`_append_vector`） | `L1709` | **L1717**（+17） |
| Task 15 正文与 G121 现象四（`HASH_DIM`） | `cli.py:175` | **`cli.py:179`**（+4：模块说明加了一段） |
| `cli.py` 里 `_cmd_mm_hybrid` 自己 | `def` 在 `1752`、开库在 `1773` | **`def` 在 L1828、先读库在 L1859、带模型开库在 L1864**（本 Task 自己改的） |

**处置**：计划里**会被下一个人读**的 8 处已就地改正（写明"原引 + 实测"），
`spec` 里那 3 处**没有动**（那是主控的文档，逐条报在这里：§4.6 那段代码块里的
`L1724 → L1741`、`L1770 → L1787`，以及 §4.6 实测一里 `_append_vector` 的
`L1709 → L1717`）。

> **对后续 Task 的推论**：**"插一行"也是一种会移动坐标的改动。**
> 本线已经为"坐标假"记过四次（G120 现象一/四、G121 现象六、§15/§19/§22），
> 这一次的形状是新的：**原来的坐标是真的，是后来那次插入让它过期的**——
> 所以"写的时候核一遍"永远抓不到它，只能靠**改动时顺手核一遍同一文件里被引的坐标**。
> **最低成本的做法**：能不带行号就不带（引函数名/常量名），带了就在改动的那次提交里核一遍。

**现象三（口径冲突，就地改正）：计划 Task 18 Step 4 写"（不许留着旧结论当'历史'）"，而派单要求"保留一句'修之前是这个错'（历史不能抹）"。**

两句**直接冲突**，而派单那句是对的：**该禁的不是"留旧读数"，是"拿旧读数当现状"**。
已在 Step 4 就地改正（写明两处文档都改成"修后输出 + 一块明标'修之前'的旧读数"），
README 与 `course_report.md` §11.7 都按这个写法落地；G121 那张交付表里
"真库那条 CLI 命令仍然跑不通"那一格也加了时效标注。

**现象四（把 API 侧的读数当成了 CLI 的预期）：派单给的"预期读数"里有一项是 `{graph_nodes: 41, relational_rows: 243, vector_scored: 214, planning_rows: 0}`——那条命令**不打印它**。**

**实测**：`work` 是 `HybridResult.work` 的读数，**CLI 只打计划四行 + 结果行**，
所以这条命令的输出里**没有**这一行。其余四项（`m = 214`、`n_live = 3720`、
`m* = 601.8` 报出 602、`relational_first`）**逐条对得上**。

> **对后续 Task 的推论**：**写读数时，把"哪个入口量到的"写在同一行**。
> 本线的 §29 就是这么记的（`n_live` 两个口径），而它照样在派单里被抄丢了一半——
> 也就是说**"同一个数在两个入口上都量得到"是一个要单独核的假设**，不是常识。

**现象五（口径收窄，已就地改正）：派单说"你只改 CLI 那一侧"，而计划 Task 18 Step 1 明确写着"要么补一个只读属性"。**

两句对同一件事给了不同宽窄的授权。**以计划为准**：补了 `MultiModelStore.vector_space_dim`
（**只读**：它逐字返回 `_current_dim()`，**没有碰** `_append_bytes` / `_commit_atomically` /
`_pending` / `_nodes` / `_vector_ids`）。如实记在这里，供 Task 16 合并前核对改动面。

**现象六（新口径）：文档里贴**真实抓取数据**时，**贴到"可核对"为止，正文截断并明标省略**。**

出处：README 那一节先把真库输出**整段**贴了进去（142 行，含十几行真实论坛正文），
主控核的时候指出方向不对——改动面表里 `data/` 那一行写着"**含真实个人信息与 cookie，
绝不入库**"，严格说它管的是目录，但**精神是"真实数据不进仓库"**。

**裁定**：**保留分数、id、顺序、计划读数与全部计数；正文只留开头一小段 +
`（正文略）`。** **"明标"是这条口径的一半**：截断而不标，读者会以为那就是全文。
**判据不受影响**——"实跑过"这件事由分数/id/顺序/计划读数支撑，不由正文支撑。

> **对后续 Task 的推论**：**这条与"原样转录"不冲突，它给"原样"划了边界**：
> 原样 = **可核对的部分逐字**；含个人信息的正文不属于"可核对的部分"。
> 引真实数据的地方（本计划 L1100 那一带的完成标准、Task 14 的迁移读数、各报告）
> 一律照此办理。

**现象七（"两处各定了一次"这句要精确到什么程度）：hash 的维度的**字面量**其实不止两处。**

实测（`git grep`，`src/` 与 `scripts/`）：

| 出处 | 值 | 它是哪一侧 |
|---|---|---|
| `src/sentidb/embedding/hashing.py:14` | `dim: int = 128`（类默认） | 建库侧（兜底） |
| `src/sentidb/relational/loader.py:609` | `HashingEmbedding(128)` | 建库侧（生产） |
| `scripts/migrate_line5_task14.py:50` | `MM_MODEL = HashingEmbedding(128)` | 建库侧（真库） |
| `src/sentidb/cli.py:179` | `HASH_DIM = 512` | **查询侧**（就是它） |
| `scripts/measure_line5_task13_hybrid.py:54` | `DIM = 128` | 测量脚本 |

**"两处各定了一次"成立**——指的是**两个互相不一致的写入方**（建库侧 128 / 查询侧 512）。
但若把这句话读成"代码里只有两个字面量"，**那是错的**（实测 5 处）。
**修完之后还剩两个写入方**：类默认与 loader 的显式，**同值、且都在建库侧**
（写与读用同一个模型，不构成"两份状态"）；查询侧**不再有**自己的维度——
它读库。这也是"判据 1 为什么必须在**两个维度**上各有一条用例"的原因：
只要查询侧还留着任何一个自己的默认值，这一格就没关死。

**（本 Task 的收尾四查）**：全量 `1997 passed, 1 deselected`（Task 18 之前 1992）、
`python scripts/check_doc_references.py` 零悬挂、`git grep -n "MUT" -- src/` 零残留、
`git status --porcelain` 为空。**没碰** Task 17 要改的那一片。

**G123 —— Task 19 交付：裁定①（"可向量化"按实体判）两半各一次提交、裁定②（零向量在排序路径上跳过）**扩到了两条排序路径**、裁定③（查询向量自己是零向量照旧报错）一个字没动；同一轮里**实测推翻了派单里三处说法**（用错了口径常量、`get_vector` 不会 raise、"① 之所以必需"的机制），并把派单**没有**算进改动面的一处（`_score`）补上——不补的话"三种顺序结果相同"只是**在这份数据上碰巧成立**。**

## 现象一（本轮的主交付）：真库那 23 条零向量，修前 `vector_first` 退出码 1，修后三条路结果逐条相同

**真库**：`build/mm_real/mm`（只读用法；**逐文件长度+SHA256 比对确认一个字节没变**），
种子 `c329b6c208d187555c62c232a40ecf15`（= 候选最多的那个，`m = 214`）、
`--min-voteup 100 --query 中美关税对市场的影响 -k 10`：

| order | 修前（本次改动之前那一版） | 修后（HEAD） |
|---|---|---|
| `graph_first` | `41 / 1131 / 214 / 243`，10 条，退出码 0 | **`41 / 1131 / 214 / 243`，10 条，退出码 0**（一字未变） |
| `relational_first` | `41 / 243 / 214 / 0`，10 条，退出码 0 | **`41 / 243 / 214 / 0`，10 条，退出码 0**（一字未变） |
| `vector_first` | **`ValueError: 零向量没有方向，余弦相似度无定义（库里这条向量全是 0）`，退出码 1** | **`41 / 80 / 3697 / 243`，10 条，退出码 0** |

（四个数 = `graph_nodes / relational_rows / vector_scored / planning_rows`；`m = 214`、
`n_live = 3720`、`m* = 602` 不变。）

**三条 CLI 命令的输出里那 10 行**（分数+`src_id`+正文）**逐行相同**（`Compare-Object` 空）。
`vector_scored` 从 3720 变成 **3697 = 3720 − 23**：那是"真的打了几条分"——
23 条零向量**连名次都不进**（口径变更见现象五）。

**老库的行为一字不变**（这是"不敢放行"那一支的现场读数，也是向后兼容的证据）：
真库的 `schema.json` 里**没有** `vector_text` 段（Task 14 迁出来的），所以校验器读作
"**一条口径都不知道**"⇒ 退回"可向量化的实体都要有向量行"：

```
$ python -m sentidb.cli mm-hybrid --store build/mm_real/mm --follower c329b6c2… \
      --query "中美关税对市场的影响" -k 10 --order vector_first --embedding hash --verify
I-MODEL：验了 11525 条实体；投影命中 graph=4115, row=7410, vector=3720
没有实体缺投影
```

——那 23 条零向量**照样算"有向量"**（口径未记 ⇒ 不敢放行），`verify()` 一个缺口都不报。
换句话说：**本次改动对"已经存在的库"是纯增量**（把它们**查得动**），
**不会**把它们的校验结论改红；而"新库不写零向量"只对**按新代码建的库**生效。

**缺陷的链条**（探针 `_scratch/probe_task19_zero_vectors.py`，逐条数出来，不是推的）：

* 活向量 3720 条、`dim = 128`，按 kind `{question 1398, answer 1439, article 331, pin 552}`；
* **向量全 0 的实体 23 条**（answer 6 + pin 17）；
* 这 23 条**恰好**就是"装载器算向量用的那一列（`MM_VECTOR_TEXT`）为空"的那些，
  **也恰好**就是"三个文本列全空"的那些——三个集合**逐条相等**（差集 0/0/0）；
* `HashingEmbedding(128).embed([""])[0]` **全 0** ⇒ 空文本的向量没有方向；
* 那 23 条的赞同数升序 `[0×19, 1, 1, 3, 17]`（pin 没有 `voteup_count`）——
  **一条都不 > 100**，所以另外两条路的 `voteup_count > min_voteup` 把它们筛掉了，
  这就是"真数据掩盖了这个问题"的证明。

| 判据 | 做法（落点） | 读数 |
|---|---|---|
| ① 装载路径：没有文本 ⇒ 不写向量行 | `loader.load_all_multimodel`（`MM_VECTOR_TEXT` 那一列为假值 ⇒ `put_row`，**不是** `put(…, vector=None)`） | 夹具里四个 kind 各一条没有文本的实体 ⇒ `vector_live_rows` **恰好**等于有文本的那 5 条 |
| ① 校验侧：`verify()` 不要求它有向量 | `multimodel.MultiModelStore.verify()` + `_nothing_to_vectorize` | `gaps == ()`、`ok`/`fully_verified` 真、`checked = 16`、`hits("row") = 14`、`hits("vector") = 5` |
| ① 的口径**只有一份**且**落盘** | `schema.json` 的 `vector_text` 段（`create_multimodel_store` 传 `MM_VECTOR_TEXT`，与 `embedding.name` 同一时机） | 关掉再开读回来 == `MM_VECTOR_TEXT` |
| ② 排序路径跳过 | `_vector_first` + `_score` | 四种 `order`（含 `auto`）都跑通、零向量那条**不在结果里** |
| ③ 不许被做掉 | `_cosine` 那两句 + `_query_vector` 那句，**一个字没改** | `_cosine([0,0],[1,0])` / `_cosine([1,0],[0,0])` / `hybrid(vector=[0,0])` 三处都照旧抛 |
| 变异 | `scripts/mutation_line5_task19_textless.py`（15 + 2 RC） | **15 杀 / 15**，两条反向 canary 存活；全量 **2008 passed, 1 deselected**（基线 1997） |
| 提交 | `31dea13`（裁定①）+ `801f707`（裁定②）+ `9d36b68`（变异测量 + Task 13 锚点） | —— |

## 现象二（派单里**错**的第一条）：口径常量用错了——`MM_BODY_SOURCES` 不是装载器算向量用的那一份

派单写"按装载器**自己用的那个文本来源**判（`MM_BODY_SOURCES` 那套口径，`loader.py:387`）"。
**实测**：装载器用的是 `MM_VECTOR_TEXT`（`loader.py:589`，用在装载循环里那一行）：

```
$ git grep -n "MM_VECTOR_TEXT\|MM_BODY_SOURCES" -- src/
src/sentidb/relational/loader.py:387:MM_BODY_SOURCES: tuple[tuple[str, str, str], ...] = (
src/sentidb/relational/loader.py:589:MM_VECTOR_TEXT: dict[str, str] = {"question": "title", ...}
src/sentidb/relational/loader.py:646:        text_column = MM_VECTOR_TEXT[kind]
src/sentidb/relational/loader.py:669:    for table, owner_type, column in MM_BODY_SOURCES:
```

`MM_BODY_SOURCES` 是**派生 `contents` 表**的三来源（回答/文章/想法 → `body_text`/`excerpt`/`body_text`），
**里面根本没有 `question: title`** 这一条。两者在**本题的真库上恰好同解**（因为那 23 条的
三个文本列都空），但"question 的向量文本是 `title`"这件事只有 `MM_VECTOR_TEXT` 说得出——
用错那一份，**问题**这一类实体的文本口径就丢了。**按 `MM_VECTOR_TEXT` 判是对的。**

## 现象三（派单里**错**的第二条）：`get_vector(零向量的 key)` **不会 raise**

派单写"点名取一条零向量仍然报错（`get_vector(key)`）"。**实测推翻**：`get_vector`
只按 `row * dim * 4` 读字节、**从不调 `_cosine`**——探针把真库 **3720 条向量全读了一遍**
（含那 23 条），**一次都没抛**：

```
$ python _scratch/probe_task19_zero_vectors.py
[集合 A] 向量**全 0** 的实体：23 条      ← 全部由 store.get_vector(key) 读出来判定
```

裁定③真正的落点是 **`_cosine`**（两侧都管）与 **`_query_vector`**（查询向量自己是零向量）：
"查询向量是零向量"这件事**只能**由它们拦（`_check_vector` 只校验形状、不校验方向）。
裁定② 落下去之后，"库里这条向量全是 0"那一支在排序路径上不再可达，**但查询侧那一条永远可达**——
所以 Step 4 的判据就落在那里（主控随后把这条纠正写进了计划 Task 19 的正文与 spec §6.2）。

## 现象四（派单里**错**的第三条）：那句"②单独不够"的**机制**是错的，而它逼出了**第四条改动**

派单写："只要有**一条『没有文本、而赞同数又达标』的回答**，② 单独就会让三种顺序给出不同结果
（**另外两条路当候选**、`vector_first` 跳过它）"。

**实测**（夹具 = 四个 kind 各一条没有文本的实体，其中那条回答 `voteup = 800 > 100`、
作者被关注；四组配置的完整读数在 `_scratch/probe_task19_four_configs_output.txt`）：

| # | 配置 | `graph_first` | `relational_first` | `vector_first` |
|---|---|---|---|---|
| 1 | 原样（`31dea13^`） | 抛"零向量没有方向" | 抛"零向量没有方向" | 抛"零向量没有方向" |
| 2 | **只②** | 抛"零向量没有方向" | 抛"零向量没有方向" | **跑通 `[100]`** |
| 3 | **①+②** | 抛"**却没有向量可取**"（answer:101） | 抛"却没有向量可取" | 跑通 `[100]` |
| 4 | **①+②+`_score`**（HEAD） | **跑通 `[100]`** | **跑通 `[100]`** | **跑通 `[100]`** |

所以："另外两条路**不是**当候选，而是在 `_score` 里**当场抛**"（第 1/2 组）；
而 ①+② 之后它们**照样抛**（换成"却没有向量可取"）——也就是说 **①+② 并没有修好
"三种顺序结果相同"这条核心判据，只是把分歧从一条路搬到了另外两条路**（第 3 组）。
第 4 组才是这条裁定真正要的读数：**三条路都跑通、结果逐条相同、那条没有文本的实体三条路都不出现**
（`relational_part` 里它**仍在候选里**：跳过发生在打分那一步，不在取数那一步——"不在结果里"
与"不在候选里"分得开）。

**处置**：主控核准把 `_score` 也纳入改动面（"一个无法打分的候选在相似度查询里不可能是答案"
是裁定② 的同一条理由）；`_cosine` 依旧一个字没改。

## 现象五（口径变更）：`work["vector_scored"]` 从"`m_rows` / `n_live`"改成"**真的打了几条分**"

跳过发生之后，原来那两个数就是**假读数**（报"给 214 条候选打了分"而实际只打了 213 条、
报"扫了全库 3720"而实际只给 3697 条打分）。真库上因此：`vector_first` 的
`vector_scored` **3720 → 3697**；`plan.n_live` 仍是"向量投影里活着的行数"（**代价模型**用它，
两个数各有各的口径，都写在 `HybridResult` 的 docstring 里）。文档里两处旧口径
（报告 §4.1 那一格、计划 Task 13 的三种顺序表）由主控按新口径改掉——Task 13 的库**没有零向量**
（`_load` 写的是显式非零向量），所以那两个数**当时碰巧相等**，两处都补了这句。

## 现象六（派单没提、但会当场打红）：Step 1 让 `test_oracle::test_put_is_called_exactly_once_per_entity` 的**仪器**漏了一条路

那条用例数的是 `calls["put"] == 12`，而夹具里**恰好有一条空正文回答**（answer 12）——
裁定① 让它走 `put_row`，读数从 12 掉到 11。**处置按主控核准的"加强不放松"**：
`_migrated` 的计数器同时包 `put_row`，断言改成"**一次提交 = `put` + `put_row` == 12**"，
并**新增**"`put_row` 恰好 1 次（就是那条没正文的）、`put` 恰好 11 次"——
判据（一个实体一次提交）一条没松，多了一条读数。第二遍装载那条也从 `== 24` 改成
`put + put_row == 24`（并新增 `put_row == 2`）。

## 现象七（两条既有用例被**取代**，按主控给的三条件）

裁定① 与裁定② **故意改变**了两个行为，钉着旧行为的两条断言因此必须**取代**（不是放宽）：

| 用例 | 旧断言（旧读数） | 新断言 |
|---|---|---|
| `test_it_refuses_a_candidate_that_has_no_vector` → **`test_it_skips_a_candidate_that_cannot_be_scored`** | `relational_first` / `graph_first` 抛"却没有向量可取" | 三条路**都跑通**且都只返回 `[1000]`；`relational_part` 仍枚举到 2 条；`vector_scored == 1` |
| `test_a_zero_vector_is_refused_instead_of_scoring_zero` → **`…_is_skipped_but_never_scored_as_zero`** | 库里那条零向量 ⇒ `hybrid()`（`auto` 走 `vector_first`）抛"零向量" | **前三块一字不动**（`_cosine` 两次抛、查询侧零向量抛）；只有第四块改成"四条 order 都跑通、那条实体不在结果里、`vector_scored == 1`" |

三条件都写进了用例 docstring：**保留其余每一条断言**、**新断言不少于旧的**、
**写明"这条断言被 spec §6.2 的裁定取代"并写出旧读数**。

## 现象八（**一类**缺陷，不是一处）：变异脚本的锚点是**源码文本的快照**

本次改动把 `scripts/mutation_line5_task13_hybrid.py` **四处**同时打断
（主控先发现了一处，我核出另外三处）：`A_WORK_VF` 引的 `"vector_scored": n_live`、
`A_SKIP_NOVEC` 引的那段"缺向量 ⇒ 当场报错"（已被裁定②**删掉**）、
以及两个**被取代的用例名**。失效有**两种表现**：

* 锚点找不到 / 用例名不存在 ⇒ `CANARY-FAILED` / `no tests ran`（**骨架错误**）；
* 锚点找得到、用例不红 ⇒ 才是**真存活**。

**两者的结论正好相反**，混起来就会得出"这条变异杀不掉了"这种反向结论
（G118 的 M04 就是这么混过一次）。处置：锚点与用例名跟着更新；`M15` 从"静默跳过"
**换成同一件事的另一面**（"照旧抛"，与 `mutation_line5_task19_textless.py` 的 M06 配对）；
脚本 docstring 里加了一张"锚点失效对照表"。实测重跑 `M10 M15 M16 M25`：**4 杀 / 4**。

> **对后续 Task 的推论**：**改源码里被锚点引到的那几行时，顺手重跑一遍引用它的变异脚本。**
> 本线的脚本已经互相引用源码文本（Task 13 引 `multimodel.py`、Task 19 又引同一段），
> 而"锚点过期"与"变异存活"在输出里长得**几乎一样**（都是一条 `[??]` 行）。
> 最低成本的做法：脚本自己那条"锚点恰好一次"的预检**已经在做**了，
> 所以**跑一遍就知道**——**别凭印象说"那条变异杀不掉"**。

## 现象九：读数的**两个数**必须连口径一起给（`n_live` vs `vector_scored`）

真库上 `--order vector_first` 修后的 CLI 打的是 `n_live = 3720`（计划那一行），
而 API 侧的 `work["vector_scored"] = 3697`（真的打了几条分）——**两个数都对，口径不同**。
同一件事在本线已经付过一次代价（G122 现象四：派单把一个 API 侧的读数当成了 CLI 的预期输出）。
这里的差别是**新的**：不是"哪个入口能量到"，而是"**同一个入口上两个数**"。

> **对后续 Task 的推论**：**派单给预期读数时，把口径写在数旁边**；
> 而**改动一个读数的语义**（这次是 `vector_scored`）时，**在提交信息里点名**——
> 它会让报告、计划、变异脚本里的旧数字**同时过期**。

## 现象十（已知边界，没做，写清为什么）

`put_row` **不碰向量投影**。所以"文本原来有、这次空了"（同一个身份写第二遍、而原始数据变了）
会留下那一条**旧向量**。装两次同一份数据不受影响（幂等那条既有用例钉着），
而"清空文本"要真的下掉向量行才算数——那要动向量段（`_vectors` 那一片是另一个 Task 的面，
本 Task 的改动面被明确划在装载路径 / `verify()` 的逐实体判定 / 两条排序路径上）。
`loader.load_all_multimodel` 的注释里写着这条边界。

> **对后续 Task 的推论**：**"幂等"与"二次装载的语义"是两件事**。
> 夹具里"文本从有到空"这一格今天**没有用例**，因为要造它得先有一份"改过的原始数据"。

## 现象十一（口径，主控已抄进计划）：**能引名字就不引行号**

G122 现象二给的最低成本做法是"带了行号就在改动的那次提交里核一遍"。**本 Task 实测：
那条办法不够**——因为它要求的是"每次改完再核一遍"，而**漏一次就是一次坐标假**：

| 处 | 原文 | 实测 | 是谁的 |
|---|---|---|---|
| `loader.py` 的 `load_all_multimodel` docstring | "`MM_VECTOR_TEXT`，`loader.py:579`" | 常量被**本次自己那几行插入**推到 **589** | **我的**（写的时候那一刻是对的，改完就过期） |
| `multimodel.py` 的 `create` docstring | "（`cli.py:67` 那条裁定…）" | `cli.py:67` 是**空行**，那条裁定在 **`cli.py:82`**（被 module docstring 前面插的 15 行推走） | **既有的** |
| 主控同一轮核的两处 | `loader.py:639-640`（`counts["puts"]`）/ `seal_graph` 的 1331 | **694**（差 52 行）/ **1387** | 主控自己的 |

**裁定**：**能引名字就不引行号**（`MM_VECTOR_TEXT` / `counts["puts"]` / `seal_graph` 本身就足够定位，
而且**永不过期**）；只有在"名字有歧义、必须指到某一句话"时才带行号，那就在**改动的那次提交里**
核一遍并把"原引 + 实测"都写下来。**本 Task 自己那处直接删了行号**（`loader.py`），
既有那处改成 `cli.py:82` 并注明"这是既有的坐标假、不是本次造成的"（提交 `b4ae66f`）。

> **对后续 Task 的推论**：**"改完再核一遍"是一种纪律，而"不写行号"是一种设计**——
> 纪律要靠人每次都记得，设计不用。这一线为坐标假已经付过**六**次代价（G120 现象一/四、
> G121 现象六、G122 现象二、G123 现象十一里的两处），**该换设计了**。

## 收尾四查（Task 19 交付当时）

| 查什么 | 读数 |
|---|---|
| 全量 `python -m pytest -q` | **2008 passed, 1 deselected**（基线 1997；裁定① 那一次提交 +9 条、裁定② +2 条） |
| `python scripts/check_doc_references.py` | 扫 218 个文件、引用 4979 处，**悬空 0** |
| `git grep -n "MUT" -- src/`（裸前缀） | **空**（变异脚本跑完自动还原，脚本自己再核一次 `git diff --quiet`） |
| `git status --porcelain` | **空**（计划文件那一条已由主控提交，不在工作区里） |
| 真库 `build/mm_real/mm` | 只读用法；**逐文件长度+SHA256 与"动手之前"的快照一致**（27 个文件在第一次探针之后完整比对过一次，全一致；最后一次复核时 13 个可读的全部一致，另 14 个行段/索引被另一个 agent 的 `accept_task19_real.py` 占着读不到——那 14 个**正是**上一次已比对过的那批） |

# G124 —— Task 20：装载完成的库**没有派生邻接**，而**三处都不会报错**

（2026-10-01。执行者实测；本条目由执行者写、主控合并进计划。）

## 现象（真库实测，不是推的）

生产库 `build/mm_real/mm` 的图侧**只有 `follow.edges`（69,955 字节）**，
**没有 `follow.out` / `follow.in`**：

```
$ Get-ChildItem build/mm_real/mm | Where-Object Name -like "follow*" | Select Name,Length
follow.edges  69955
```

根因：**CSR 是封存时构建的**（spec §5.3），而 `seal_graph`（`multimodel.py`，
`MultiModelStore.seal_graph`）在**生产路径上零调用方**：

```
$ git grep -n "seal_graph" -- src/ scripts/
src/sentidb/multimodel.py:  def seal_graph(...)      # 定义那一行
$ git grep -n "seal_graph" -- tests/
tests/test_unified_commit.py:887 / :981 / :1038      # 三处测试，仅此而已
```

## 三处都不会报错 ⇒ 一个**全绿的空缺**

| 谁会看见 | 为什么不说话 |
|---|---|
| 读路径 | CSR 不在就**退回扫边段**，答案**逐条相同**（`_neighbors` 的两条分支） |
| `verify()` | `graph_gaps` 第一句就是"**还没封存：CSR 本来就该没有，这不是缺口**"（裁定第 1 句） |
| Task 14 的四条验收判据 | 没有一条问"派生邻接在不在"（它们问行数、投影、逐行相同、`put` 次数） |

交付当天全量用例是绿的。**这正是 spec §1.2 那条病**：两份真值（"库装载完成了"与
"库里有派生邻接"）不一致时，**没有任何一处会对起来**。

## 裁定（spec §5.3.2 与 `load_all_multimodel` 的 docstring 第 5 点）

1. **封存是"装载完成"的显式动作，不是默认行为**：`load_all_multimodel(…, seal=False)`。
   理由：它**可以被调用多次**（分阶段装载），而封存之后边段不许再加边
   （`GraphSegment.add_edge` 当场报错）⇒ 默认封存会让**第二次装载撞上那面墙**。
   一次性装满的调用方（`migrate_line5_task14.py` / `make_mm_demo.py`）显式传 `seal=True`；
   `load_all` 那条**分派**路不接这个参数（它不知道调用方装完没有）。
2. **"装载完成必须封存"由装载路径负责，不是由 `verify()` 负责**（`verify()` 不把
   "未封存"报成缺口）。两句话**合起来才闭合**：把"装载完了却没封存"在**源头**消灭，
   而不是在**事后**报出来。
3. **封的是"盘上已经有边段的那些关系"**（新口 `MultiModelStore.edge_relations()`），
   不是 `EDGE_KINDS` 全体：`seal_graph` 内部的 `_edge_segment(…, create=True)` 会**真的建出**
   一段空边段 + 两份空 CSR——那是装载器**发明**了库里没有的东西。
4. **演示库也封**（派单留给执行者裁定的那一格）。理由两条：
   * 它是"装载完成的库"，而且是 README 里**最显眼**的那一个——不封的话，照 README 敲完
     `make_mm_demo.py` 的人 `ls` 到的**正是**本条目要治的那个形状；
   * `make_mm_demo` 的 docstring 本来就说"小库能跑与真库能跑不是两回事，差别只在规模"，
     一个封一个不封，这句话就是假话。
   **前提已实测**：README 那三条命令的输出**封与不封逐字相同**（见下面"哪一条是错的"第 4 条）。

## 实测读数

### 真库重新封存（`scripts/seal_line5_task20.py build/mm_real/mm`）

不必重迁：CSR 是**从边段文件重建**的（`rebuild_csr()` 逐条读记录），所以只要
"打开库 → 封存 → 关库"。

| 读数 | 封存前 | 封存后（同进程） | 关掉再开 |
|---|---|---|---|
| `follow.edges` | 69,955 | 69,955 | 69,955 |
| `follow.out` | **不存在** | **91,980** | 91,980 |
| `follow.in` | **不存在** | **91,980** | 91,980 |
| `sealed` / `has_csr` | False / False | True / True | True / True |
| `verify()` 的 `str` | ok=True checked=11525 gaps=0 structural=[] unverified=[] projections=(('graph',4115),('row',7410),('vector',3720)) | **逐字相同** | **逐字相同** |
| 出邻接查询（出度最大的节点 9，命中 40 条） | `edge_reads +4115`、`csr_lookups +0`、`csr_fallbacks +1` | `edge_reads +40`、`csr_lookups +1`、`csr_fallbacks +0` | 同上（计数器从 0/0/0 起） |

`seal_graph("follow")` 返回 **8230**（= 4115 × 2，出 + 入的条目数），**再封一次读数不变**（幂等）。

真库那条 README 命令（`mm-hybrid --store build/mm_real/mm --follower c329b6c2…`）
在封存**后**跑出来的 header 与 10 条结果，与 README 里那段转录（封存**前**的读数）
**逐字相同**：`m = 214` / `n_live = 3720` / `m* = 602` / `relational_first`。

### 变异测量（`scripts/mutation_line5_task20_seal.py`，**12 杀 / 12**，两条反向 canary 存活）

| 变异体 | 杀它的读数（口径：目标用例，括号里是没被杀时的兜底） |
|---|---|
| M01 装载完成不再封存（`if seal:` 恒假） | 判据 1 两条（`follow.out` 不在） |
| M02 `seal` 默认改成 `True` | **全量**：`tests/test_oracle.py::test_the_migration_is_idempotent_…`（第二次装载撞墙） |
| M03 封存照 `EDGE_KINDS` 转一圈 | 零边装载那条（建出了不该建的边段） |
| M04 `seal_entries` 报关系数而不是条目数 | 条目数 6 那条 + 迁移脚本那条 |
| M05 `edge_relations()` 不筛"盘上有边段" | **零边装载那条**（详见下面"一次活下来的变异体"） |
| M06 `seal()` 不置 `_sealed`（封了还能加边） | 判据 2 那条 + `verify()` 不变那条 |
| M07 **读路径顺手把 CSR 建出来** | 判据 3（计数器）那条 |
| M08 `graph_gaps` 把"未封存"报成缺口 | 默认不封那条 + `verify()` 不变那条 |
| M09 `seal()` 只报出边的条目数 | 条目数 6 那条 + 迁移脚本那条 |
| M10 迁移脚本的 `seal=True` 去掉 | 生产路径那条（盘上没有派生邻接） |
| M11 `main()` 绕开 `migrate_into` 另写一处装载 | 调用点那条（AST） |
| M12 演示脚本的 `seal=True` 去掉 | 演示脚本端到端那条 |
| R01 / R02 空变异（loader / multimodel 各加一句注释） | **存活**（应当如此）：全量 `2019 passed / 1 deselected` |

**一次活下来的变异体（M05），以及它暴露的是一条真缺口**：第一次测量是 **11 杀**，
M05（把 `edge_relations()` 改成 `tuple(sorted(EDGE_KINDS))`）活了下来。逐条查原因，
结论**不是等价变异**：

* `EDGE_KINDS` 今天**只有 `follow` 一个关系**（`multimodel.py`）；
* 而"盘上有边段的关系"与"注册过哪些关系"的差别，**只在那个关系还没有边段时才看得见**
  ——原来那条边界用例的夹具里**有** 3 条边，于是两种实现读数一模一样。

补一条 `test_sealing_an_edgeless_load_invents_no_edge_segment`（一条关注边都没有的装载：
`seal=True` 连边段都不许建）之后，**M03、M05 双双被杀**。这条缺口**只有变异测量能发现**：
两条用例当时都是绿的。

同一次测量还把一条**代理指标**换掉了：`test_the_migration_script_has_exactly_one_load_call…`
原来是数文本（`source.count("load_all_multimodel(")`），改成按 **AST 数调用节点**，
并加了一条结构断言（那一处调用必须带 `seal=True`）——文本计数的坏处很具体：
**别人在 docstring 里提一句那个调用就会把用例改红**。

### 幂等与调用方审计（`git grep`，口径：非注释命中）

```
$ python _scratch/t20_idempotent.py            # 真库上再封一次
第二次 seal_graph('follow') 返回 8230
封存前：follow.edges=69955 sha256=73fb5e4d…  follow.out=91980 sha256=67fa7c6d…  follow.in=91980 sha256=0e1fc4f2…
再封后：逐字节相同：True

$ git grep -n "seal_graph" -- src/ scripts/
src/sentidb/multimodel.py:1387:    def seal_graph(...)          # 定义
src/sentidb/relational/loader.py:717:            seal_entries += store.seal_graph(relation)
scripts/seal_line5_task20.py:107:        written = store.seal_graph(args.relation)

$ git grep -n "seal=True" -- src/ scripts/          # 两处生产调用方都带它
scripts/make_mm_demo.py:179 / scripts/migrate_line5_task14.py:107

$ git grep -n "edge_relations" -- src/
src/sentidb/relational/loader.py:716:        for relation in store.edge_relations()     # 唯一生产调用方
```

**`seal_graph` 从"零调用方"变成"装载路径调它"**（`loader.py:717`），这就是本 Task 的判据。

## 主控这次给的规格里，**哪一条是错的**（逐条核）

| # | 规格原文 | 核的结论 |
|---|---|---|
| 1 | "生产库上没有 `.out`/`.in`" | ✅ **成立**（文件表读数，见上） |
| 2 | "`seal()` 不需要当初装载时的内存状态、且幂等" | ✅ **成立**（读代码：`seal()` = `rebuild_csr()` + 置 `_sealed`；`rebuild_csr` 逐条读边段文件）。真库上"关掉再开 → 再封一次 → 读数不变"也实测过 |
| 3 | "封存不改变 `verify()` 的输出" | ✅ **成立**（真库前后 `str` 逐字相同）。**但它有一层代价必须写明**：正因为它是真的，**没有任何读数会因为缺 CSR 而变化**——所以这条不变量**不能反过来当成"封存做没做"的证据**。这一格因此只能靠"盘上的文件在不在"来钉 |
| 4 | "演示库封不封都不改变 README 的输出" | ✅ **成立**（封/不封各建一个库、三条命令各跑一遍，`Compare-Object` 无差异）。⚠️ **但发现一件与封存无关、却会让人误判的事**：README 第 4 条命令（`--embedding bge`）**在本机现在跑不出那段输出**——它要先构造 `BgeEmbedding`，而 `sentence-transformers` 会先向 huggingface 发一次 HEAD，本机证书/网络失败 ⇒ 打印的是网络错、退出码 1，不是 README 那句"这个库是用 HashingEmbedding 建的"。加上 `HF_HUB_OFFLINE=1`（权重本机有缓存）后**逐字复现** README 那段。两边的比对都是在同一个环境下做的，所以第 4 条的结论不受影响 |
| 5 | 三个计数器的语义（"封存后 `edge_reads` **不涨**"） | ❌ **一半是错的**。`csr_lookups` / `csr_fallbacks` 的语义对；**"封存后 `edge_reads` 不涨"不成立**——CSR 那条路也要把**命中的那几条**读出来（`_neighbors` 的 CSR 分支对每个边号调一次 `edge_at`，`graph_segment.py` 的 CSR 分支）。真库实测 **+40**（命中的 40 条），不是 0。不涨的只有"读了**全部**边记录"这件事：退回扫边段读 E=4115 条、走 CSR 读 k=40 条。判据因此改写成 **k < E**（并且逐个数把 k 钉住），而不是 `== 0` |

**另外三处**（规格里的坐标与调用方表，已单独报给主控并被采纳）：

* **Step 1 的落点是错的**：计划写"落点 `loader.py:639-640`"，而 `counts["puts"] = puts`
  那两行实际在 **694 附近**（639-640 是 `_mm_placeholder(users, followee)`）——**差 52 行**；
* **`seal_graph` 的行号是错的**：计划写 `multimodel.py:1331`，执行者实测 **1384**，
  主控随后测到 **1387**——一个行号在两小时内三个值。主控据此把计划的口径改成
  **"能引名字就不引行号"**（与 Task 19 那次同一处置）；
* **调用方全表把迁移脚本记错了**：`scripts/migrate_line5_task14.py` **不调**
  `load_all_multimodel`，它调的是 `loader.load_all(store, RAW)`（按 store 类型**分派**的
  那一处，而那一处主控自己判"不该传 seal"）⇒ "给迁移脚本传 `seal=True`"这句话
  **在现状下写不出来**。落法（主控批准）：脚本直接调
  `load_all_multimodel(store, RAW, seal=True)`，`load_all` 保持纯分派。

## 这一格为什么能一直全绿（值得单独记住）

**校验器只问"封存过的那些对不对"，而没有任何人问"该封存的封存了没有"。**
后者是**装载方的责任**，而它直到这个 Task 才有归属。这与 §1.2 那条病同形，
而且比 §5.3.2 之前那三次（`btree_file.py`、`cli.py`、§4.6 批提交）更隐蔽：
那三次是"**机制没有调用方**"，这一次是"**机制没有调用方，而它的缺席被三处默认值合法化**"
（退回扫边段是对的、未封存不是缺口是对的、四条判据也是对的）。

## 推论（对后续 Task / 复查）

1. **"机制 + 判据齐全"之外还有第三个问题**：生产路径上**谁调它、什么时候调**。
   Task 16 Step 3 的调用方审计要问的正是这个——本条目是它第四次抓到现场。
2. **`load_all` 保持纯分派、不接 `seal`**：让分派者对"装完没有"有观点，
   下一个调用方就会以为封存是默认行为。
3. **派生结构不进提交点**（`.out`/`.in` 不在 `_tracked_names` 里，`seal_graph` 自己写盘）：
   这是"封存不需要重迁、也不需要换提交点"的原因；改这条要连带改"封存与提交点是否必须同时可见"。
4. **真库的产物形态要定期核**：`build/mm_real/mm` 是**本轮唯一**能证明"真数据上端到端跑通"
   的东西，而它坏了/缺东西时三处都不报错。建议把"盘上该有哪些文件"变成一条读数
   （本 Task 的 `tests/test_loader_seal.py` 只钉了**小库**；真库那条靠
   `scripts/seal_line5_task20.py` 人工核）。

## 收尾四查（本机读数）

```
$ python -m pytest -q                      # 基线（动代码前）：2008 passed, 1 deselected
$ python -m pytest -q                      # 收尾：          2019 passed, 1 deselected
$ python scripts/check_doc_references.py   # 扫了 221 个文件；引用 5143 处；悬空 0
$ git grep -n "MUT" -- src/                # 裸前缀：0 行
$ git status --porcelain                   # 空
$ python scripts/mutation_line5_task20_seal.py --check   # 14 条锚点全 OK
```

**+11 条全是新增用例**（`tests/test_loader_seal.py`），既有 2008 条**一条不删、一条不放宽**。

## 证据

* `tests/test_loader_seal.py`：**11 条**（开关两半 / 逐条相符 + 反证 / 未封存仍能加边 +
  封存过当场拒 / 三个计数器 / 不发明文件 / **零边装载不发明边段** / `verify()` 输出不变 +
  非空转 / 生产路径三条）；
* `scripts/mutation_line5_task20_seal.py`：12 条变异 + 2 条反向 canary，**12 杀 / 12**，
  **带 `--check`**；
* `scripts/seal_line5_task20.py`：真库前后读数装置（`--dry-run` 只看不写）；
* 提交：Step 1 `00aa09e`、Step 2 `834b74f`、Step 3 `0d124d7`、
  Step 5·一 `6c97f7e`、Step 5·二 `1f7f751`、Step 5·三 `4b2f9b4`。

---

# G125 —— Task 17：批提交与缓存失效时机（spec §4.6 / §4.6.1 / §4.6.2 的落地）

（2026-10-02。执行者实测；本条目由执行者写、主控合并进计划。分支 `feat/multimodel-engine`。）

**四次提交**：`b59c376`（Step 1–3：增量表 + `put_many` + 判据）、`7ff1e82`（Step 4：装载路径
接批提交 + 真库复核）、`df6b606`（判据加固：读侧"只认提交点"那一格的洞 + 一条判据加强）、
本次（Step 5：变异脚本）。全量 **2039 passed / 1 deselected**，`check_doc_references.py` 悬空 0，
`git grep -n "MUT" -- src/` 空。

---

## 一、改之前的现场（本机实测，不是推的）

### 1.1 读盘次数（`scripts/measure_line5_task17_node_map.py`，本轮独立复跑）

```
   边数 N | 节点表 reads | 节点表 lines | 向量清单 reads
      25 |           50 |        1,225 |            0
      50 |          100 |        4,950 |            0
     100 |          200 |       19,900 |            0
     200 |          400 |       79,800 |            0
实体 20 |            0 |            0 |           20
实体 50 |            0 |            0 |           50
```

`reads = 2N` 一条不差；`lines ≈ 2N²`（N 每翻倍涨 **4.04 / 4.02 / 4.01**）；实体那一路
**N 个实体 ⇒ N 次向量身份表读盘**。**与计划里记的基线逐项相同。**

### 1.2 真库尺度（`_scratch/measure_task17_real_db_before.py`，装载路径一个字没改）

```
装载耗时          337.4 秒
提交点被替换      11525 次
put 调用          7387 次（实体 7410）
put_edge 调用     4115 次（边 4115）
seal_entries      8230
```

口径：同一台机器、同一份 `data/relational.db`、走 `scripts/migrate_line5_task14.py` 的
`counting_store()` + `migrate_into()`（临时目录建库、跑完删掉），只在**类**上加了一层
`_write_commit` 计数器。**提交点是 11525 次，不是 7410**（边那 4115 笔也在换 `commit.json`）。

### 1.3 动手之前的真库现场（`_scratch/record_mm_real_before_task17.py`，只读）

```
build/mm_real/mm   follow.edges 69,955 | follow.out 91,980 | follow.in 91,980
                   nodes.map 283,020 | vectors.ids 177,278 | vectors.seg 1,904,640
verify(): 验了 11525 条实体；graph=4115, row=7410, vector=3720；没有实体缺投影
node_count=3690  edge_count=4115  vector_rows=3720  live=3720  sealed=True has_csr=True
```

**`sealed=True has_csr=True` 那两格证明 Task 20 的成果在 Task 17 动手之前是完好的**，
而它正是本 Task 最容易被顺手弄丢的东西（Step 4 的跨 Task 警告）。

---

## 二、交付

### Step 2：失效时机改成"提交点真的换了"（spec §4.6.2）

**错的不是"缓存会过期"，是把两件事绑在了一起：字节追加 ≠ 提交点变了。**

* `_append_bytes` 不再清缓存（删掉的那两行就是 `reads = 2N` 的来源）；
* **三张增量表**：
  * `_pending_node_keys` —— **只服务分配**（`_node_for` 先查它 ⇒ 同一身份一批里出现两次
    只分配一个号；`node_of` 的口径"还没提交 ⇒ None"一个字没变）；
  * `_pending_vector_rows` —— **必须对读侧可见**（`_append_vector` 在追加**之前**读
    `vector_live_rows()` 找"原来那一行"）；
  * `_pending_row_ids` —— 第三个投影上的同一个洞（主键索引在**提交之后**才写 ⇒ 走索引的
    `_row_ids_of` 看不见本批刚追加的行 ⇒ 行段两行活行）；
* `_forget_read_caches()`：两个缓存 + 三张增量表**同生共死**，只在
  `_commit_atomically()` / `_rollback()`（经 `_forget_segments`）里动；
* `_committed_lines()`：**提交点是唯一的读取入口**（模块 docstring 那句话的落地）——
  这让"缓存 = 已提交状态"成为**构造上的不变量**。

### Step 3：`put_many()`（spec §4.6.1）

* 三种操作 `PutOp` / `RowOp` / `EdgeOp`（**一个批必须能同时装实体与边**）；
* `put` / `put_row` / `put_edge` 各自抽出**不提交**的写那一半 + `_apply_row_work`，
  批与单条**共用同一份**（不是第二条写路径：有一条"逐字节同形"的用例钉着）；
* **校验时机**：钩子拼写与操作形状先于任何写盘；**值按序、按"当下"那个维度**验
  （同一批里两套维度必须当场红——不然第二条向量的字节数按第一套算，读出来是别人的向量）；
* 空批一次提交都不换；**哨兵一个字没放宽**（`put_many` 自己 `_begin()` 一次、
  `_commit_atomically()` 一次）。

### Step 4：装载路径接上批提交

`load_all_multimodel` 改走 `put_many`：**实体一批、边一批**。`migrate_into` 仍是
一句 `load_all_multimodel(store, raw_dir, seal=True)`——**Task 20 的 `seal=True` 没动**。

### Step 5：变异测量（`scripts/mutation_line5_task17_batch.py`，**10 杀 / 10**，两条反向 canary 存活）

---

## 三、读数

### 3.1 读盘次数：**两张表**（口径不同，必须一起读）

```
【表一】逐条提交                      改之前            改之后
  边 N=25/50/100/200  节点表 reads   50/100/200/400    25/50/100/200
                      节点表 lines 1225/4950/19900/79800  600/2450/9900/39800
  实体 N=20/50        向量 reads       20/50             20/50
【表二】整批一次提交（put_many，批里实体与边混装）
  边 N=25/50/100/200  节点表 reads        —              2/2/2/2
                      节点表 lines        —              50/100/200/400（**恰好 2N**）
  实体 N=20/50        向量 reads          —              2/2
                      向量 lines          —              20/50（**恰好 N**）
```

* **表二**才是判据 1 要的"行为句"：`reads` 是**与 N 无关的小常数**（节点表 2 = 批里第一次读
  + 提交之后读一次；向量清单 2 = 第一条向量之前读一次 + 提交之后读一次），`lines` 与 N
  **成线性**。**一个"加个 LRU"或"把常数改小"的实现改不动这两列的斜率**；
* **表一**改之后仍在（reads 2N→N、lines ≈2N²→≈N²/2）——**只是常数减半，斜率没变**。
  这不是"没改好"：每条边各自一次提交，就必然每条边重读一次已提交状态。

### 3.2 真库尺度（同一台机器、同一份 `data/relational.db`、同一条 `migrate_into`）

| | 改之前 | 改之后 |
|---|---|---|
| 装载耗时 | **337.4 秒** | **21.2 秒**（**15.9×**） |
| 提交点被替换 | **11525 次**（7410 + 4115） | **2 次** |
| 四条判据 | 判据 4 **红着**（`put` 7387 ≠ 实体 7410） | **全过 True** |

改之后 `--keep build/mm_real_t17`（**没有覆盖** `build/mm_real`）：

```
判据 1/2/3 与 Task 18 那次逐字相同
判据 2 整库 verify：ok=True fully_verified=True checked=11525 gaps=0
  projections=(('graph',4115),('row',7410),('vector',3697)) unverified=()
判据 4：put 0 + put_row 0 + 批里实体项 7387 + 批里行项 23 = 7410（实体 7410）一致
        put_edge 0 + 批里边项 4115 = 4115（边 4115）一致
        没有文本的实体 23（该是 23）一致
        提交点被替换 2 次（改之前 11525）一致
四条判据全过：True
```

CLI 在新库上也跑通了（`exit=0`）：`m = 214` / `n_live = 3697` / `m* = 598` / `relational_first`
（`m* = 0.162 × 3697`，公式照旧；Task 18 那次的 `n_live = 3720 / m* = 602` 是**另一个库**）。

### 3.3 两个真库逐项比：批化**没有改变库的形状**（`_scratch/compare_mm_real_task17.py`）

盘上同时留着批化之前（`build/mm_real`，Task 18 那次建的）与批化之后（`build/mm_real_t17`）
⇒ 这是**两个独立产物的对照**：**43 项相同 / 7 项不同**，而**7 项全部归属 Task 19 裁定①**。

* **相同**：七张表行数；五个行段 + 十七个 `.btree` + `nodes.map` + `follow.edges` 的**字节数**；
  `verify()` 的 `ok`/`fully_verified`/`checked=11525`/`gaps=0`/`unverified=()`；
  `node_count`/`edge_count`/`sealed`/`has_csr`/`embedding_recorded`；
* **`follow.out` / `follow.in` 各 91,980 字节**（Task 20 的派生邻接**没在批化里丢**）；
* **不同**：`vector` 3720→3697、`vectors.ids` 177,278→176,206、`vectors.seg` 1,904,640→1,892,864、
  `schema.json` 1,455→1,576。**归属证明**：只在旧库里有向量行的身份**恰好 23 条**，
  而那 23 条**正是**真数据里没有文本的实体（用装载器自己的 `MM_VECTOR_TEXT` 从原始数据
  算出来，**集合相等 True**）；`vectors.seg` 少 **11,776 = 23 × 512**（128 维 × 4 字节）✓；
  `schema.json` 差的 121 字节是 `vector_text` 那一段（Task 19 才写）。

### 3.4 变异测量（10 杀 / 10，两条反向 canary 存活）

| 变异体 | 杀它的读数（口径：目标用例） |
|---|---|
| M01 增量表查了但不合并（`_node_for` 不先查增量） | `test_a_batch_allocates_one_node_number_per_identity` |
| M02 向量增量对读侧不可见 | `test_a_second_write_of_one_identity_in_a_batch_keeps_exactly_one_live_row_and_vector` |
| M03 行增量不可见（`_row_ids_of` 不补本批的行） | 同上 + `test_one_identity_written_twice_with_an_edge_in_the_same_batch` |
| M04 缓存永不失效（提交点换了也不丢缓存） | `test_a_committed_batch_is_visible_to_the_next_one` + `…one_node_number_per_identity` |
| M05 `put_many` 逐个提交 | `test_a_batch_of_entities_and_edges_replaces_the_commit_point_exactly_once` + `test_the_production_loader_replaces_the_commit_point_twice` + `test_the_commit_counter_would_see_a_one_by_one_writer` |
| M06 `put_many` 失败时不回滚 | `test_a_bad_operation_in_the_middle_of_a_batch_leaves_none_of_them` + `test_a_batch_failing_after_a_row_is_written_leaves_none_of_them` |
| M07 追加时又清缓存（把 Task 17 删掉的那两行放回去） | `test_the_node_map_is_read_a_constant_number_of_times_per_batch` + `…vector_id_table…` |
| M08 提交/回滚不清节点增量 | `test_a_rolled_back_batch_leaves_no_node_numbers_visible` |
| M09 批的形状校验不验钩子拼写 | `test_a_batch_whose_shape_is_wrong_writes_nothing` |
| M10 读侧不按提交点切（读整个文件） | `test_the_reader_only_sees_the_commit_point` |
| R01 / R02 空变异（纯注释） | **存活**（全量 2039 passed）✓ |

`--check` 只核锚点（12/12 OK）、不动任何字节，且跑之前要求被改文件 git 干净。

---

## 四、本 Task 自己抓出来的两个洞（都不是"看代码觉得对"）

1. **读侧"只认提交点"的兜底漏了一格**（`df6b606`）：`_committed_lines` 原来在
   "提交点里没有这个名字"时**读整个文件**——那**把两件事混成了一件**：没有提交点的老库
   （该认账、读全部）与"有提交点、但这个文件不在里面"（该读 **0** 字节）。
   第二格是**新写的用例当场抓出来的**（事务在飞、绕过 `_append_vector` 直接追加一行，
   读侧**看得见**它）。后果不是报错，是缓存含了本批未提交的行 ⇒ 行号**错位一格** ⇒
   读出来是**别人的向量**。修法与 `_recover()` 逐字同一个口径（`lengths.get(name, 0)`）。
2. **一条判据对它要杀的变异体恒真**：`test_a_rolled_back_batch_leaves_no_node_numbers_visible`
   的第二批原来用**同一对身份**（a、b）——一个"回滚没清增量表"的实现会从残留的增量里拿到
   **同样的两个号** ⇒ 判据照样绿。改用**不同的身份**（b、c）之后，M08 当场被杀。

---

## 五、主控这次给你的规格里，哪一条是错的？（逐条核）

### 第 1 条：「基线是 `reads = 2N` / `lines ≈ 2N²`」——**对**（我独立复跑过）

```
$ python scripts/measure_line5_task17_node_map.py
     25     0 |            50          1225 |              0
     50     0 |           100          4950 |              0
    100     0 |           200         19900 |              0
    200     0 |           400         79800 |              0
      0    20 |             0             0 |             20
      0    50 |             0             0 |             50
```
与计划逐项相同（4.04 / 4.02 / 4.01）。**这一条是对的。**

### 第 2 条：「`self._nodes = None` 在 L1425/L1579、`self._vector_ids = None` 在 L1423/L1578」——**错：全部差 +56 行**

按名字找（`git show b59c376^:src/sentidb/multimodel.py`，即**改动之前**那一份）：

```
$ git show b59c376^:src/sentidb/multimodel.py | Select-String "_nodes = None|_vector_ids = None|def _committed_vector_ids|def _node_map|def _append_bytes|def node_of|def _append_vector"
1479: self._vector_ids = None        ← 计划说 L1423（+56）
1481: self._nodes = None             ← 计划说 L1425（+56）
1634: self._vector_ids = None        ← 计划说 L1578（+56）
1635: self._nodes = None             ← 计划说 L1579（+56）
1466: def _append_bytes              ← spec 说 L1410（+56）
1697: def _committed_vector_ids      ← 计划说"Task 18 之后 L1641"（+56）
1773: def _append_vector             ← 计划说"Task 18 之后 L1717"（+56）
1797: def node_of                   ← spec 说 L1724（+73）
1843: def _node_map                 ← spec 说 L1770（+73）
```

* **结构对**（两处重置点，而且 `_append_bytes` 里是"先 VECTOR_IDS 后 NODE_FILE"、
  重置那条路是"先 `_vector_ids` 后 `_nodes`"——与计划写的次序一致）；
* **坐标全错**：与 `_append_bytes`/重置路径相关的六处**一律 +56**，
  `node_of`/`_node_map` 是 **+73**。**按名字找是对的，照行号找会读到别的行。**

### 第 3 条：「spec §4.6.2 的裁定：两个缓存都改，但**增量表对读侧的可见性不同**」——**对**，那一处不同是：

* **`_nodes` 的增量只服务分配**：`_node_for` 先查 `_pending_node_keys`；而 `node_of` 是
  **公开读数**，它的 docstring 口径"没出现过（**或还没提交**）⇒ `None`"**一个字没变**，
  `key_of` / `node_count` / `verify()` 也全按"已提交"读。**判据**：
  `test_the_node_delta_serves_allocation_only`（事务中途：`_node_for` 两次都给 0，
  而 `node_of` 仍是 `None`、`node_count()` 仍是 0）；
* **`_vector_ids` 的增量必须对读侧可见**：`vector_live_rows()` 把 `_pending_vector_rows`
  并进结果——因为**写侧自己就是读侧**：`_append_vector` 在追加**之前**调
  `vector_live_rows()` 才知道"原来那一行"是谁。看不见 ⇒ `old is None` ⇒ 不记死
  ⇒ 提交后**两行活行**（违反 I-MODEL）。**判据**：
  `test_a_second_write_of_one_identity_in_a_batch_keeps_exactly_one_live_row_and_vector`。

一句话：**"谁需要看得见"不同**——节点那边问的是"分配要不要去重"，向量那边问的是
"写之前要读自己刚写的"。**裁定成立。**

### 第 4 条：「`put_many` 的批里必须能同时装实体与边」——**对现状不成立**（它是对**要造的接口**的要求）

```
$ git show b59c376^:src/sentidb/multimodel.py | Select-String "def put_many|def batch"
（无输出）
$ git grep -n "put_many" b59c376^ -- src/          # 退出码 1（无匹配）
$ git grep -c "def batch" b59c376^ -- src/         # 退出码 1（无匹配）
```

**改动之前根本没有批接口**（`put_many` 是本次新造的）⇒ 这句话不是对现状的描述，
而是**对接口的要求**；spec §4.6.1 那句"接口却只长在实体那条路上"说的是**它自己那张表**
（`| 批量（put_many() 或 batch()）|` 只定义了多实体），不是现状。
**要求成立且必须满足**：我实现的是**异质操作列表**，并用两条读数钉住"真批了"与"只批了一半"——
`test_a_batch_of_entities_and_edges_replaces_the_commit_point_exactly_once`（一批 ⇒ **1** 次）
与 `test_the_commit_counter_would_see_a_one_by_one_writer`（只批实体 ⇒ **1 + M** 次）。

### 第 5 条：真库尺度复核——**两个数都要写，而计划里那两个数一个是别人的、一个算错了**

* **"431.6 秒"**：那是 **Task 14 那次**的读数（spec §4.6 的表）。本机、同一份数据、
  **改之前**的实测是 **337.4 秒**（Task 18 那次是 381.3 秒）。**三个数三个口径**，
  我在 `scripts/migrate_line5_task14.py` 的 docstring 里写成了**一张带口径的表**；
* **"7410 次提交"——错**：真库的提交点是 **11525 次** = 7410（实体）+ 4115（边），
  **边那 4115 笔也在换 `commit.json`**。与 `verify()` 的 `checked=11525` 是同一个数（互证）；
* **改之后：21.2 秒 / 2 次**（15.9×）——**明显变快了**，不是"没有变快"。

### 第 6 条（额外，计划 Step 1 的预期）：「改之后该看到：节点表 reads 塌成小常数、lines 掉到 ≈2N；向量那一列同样塌下来」——**只在批那一路成立**

那三句话挂在"**同一份夹具**"上，而现成脚本的默认那一路（表一）是**逐条提交**：
改之后它仍是 `reads = N`、`lines ≈ N²/2`，**向量那一列还是 N**（见 §3.1）。
**改之前更没有"其间不提交"这种写法**（那时没有批接口）⇒ "同一份夹具的前后对比"
在这条判据上**不成立**：能对比的是**同一份工作的两种提交粒度**（表一 vs 表二）。
判据本身（"其间不提交 ⇒ reads 不随 E 增长"）是对的，**错的是"用现成脚本默认那一路就能看到它"**。
我把两张表都留在同一个脚本里、并把口径写在表头（`scripts/measure_line5_task17_node_map.py`）。

### 第 7 条（额外）：`migrate_line5_task14.py` 的判据 4 **在真数据上今天就是红的**

`counting_store` 原来只包了 `put` 与 `put_edge`，而 **Task 19 裁定①** 之后有 23 条没有文本的
实体走 `put_row` ⇒ `put` 是 **7387** ≠ 实体 **7410**。它**只在真库那条路上跑**（不进默认套件）
⇒ **一个全绿的空缺**（与 Task 20 治过的同一种病，只是这次是"上一个 Task 改了行为、
下一个 Task 的判据过期了"）。已按"取代三条件"改成**第三个形态**并把三个形态连旧读数写进脚本。

### 第 8 条（额外）：`_scratch` 的读数**不入库**

`_scratch/` 在 `.gitignore` 里（`_*/`）⇒ 本条目里的脚本与输出**只在工作区**。
留得住的副本是这份 G 条目与计划本身（`_scratch/G125_task17.md` → 主控合并）。

---

## 六、已知边界（没做的、做不了的）

* **`put_many` 没有 `_pause_before_commit` / `_pause_after_commit` 钩子**：真进程 kill 那两条
  用例是**单条**路径上的（`put` / `put_edge`），批与它们共用同一个 `_commit_atomically()`，
  所以"崩在提交之前"的语义逐字相同；批自己的 kill 用例**没写**（不是"写了没过"）；
* **逐条那一路（表一）的斜率没变**：`put_edge` 一条一次提交 ⇒ 一次整表读。要它也不随 E 增长，
  只能把"每条一次提交"本身改掉——那是另一个决定（交互式写入要的就是单条提交）；
* **`_scratch/` 不入库**：本条目引的四个脚本（before 读数、现场记录、两库对照、变异输出）
  都在工作区，不入 git；
* **真库那一次不进默认套件**（计划 Step 4 的原话）⇒ 批化本身由
  `test_the_production_loader_replaces_the_commit_point_twice`（夹具尺度）钉着，
  真库那一趟只作为读数。
