"""线 5 Task 3（持久化 B+ 树 `btree_file.py`）的变异测量。

做法与线 5 其余几个变异脚本逐字同源（`mutation_line5_task2_identity.py`；
另一支针对内存版 B+ 树的脚本已随 C 批删除）
（G66 的第 ③ 条办法：工作区里原地改、跑、改回）。每条变异体带唯一标记
（`MUTB..` / `MUTR..`），改完先在子进程里 import 目标模块、从 `inspect.getsource`
里确认标记在、并打印 `sentidb.__file__`（必须是工作区的 `src/sentidb/...`）——
没有这一步，"全杀"可能量的是没改过的代码。这个项目被假绿骗过两次。

## 落盘这一层特有的一类变异

内存版（`btree.py`）的变异体都改"算法"，这里多一类**改"写回"**的：
页式实现里"内存里对、盘上不对"是可能的（页缓存把错掩盖到重开为止），
所以每条盯写回的变异体，目标用例里都必须**真的重开一次**。
B01（忘了写回父结点）就是这一类；顺带它也是**计划那条 6 键用例杀不掉**的那一条
（当时单独探过，见 G105）。

## `_rebalance`

B05 是"删除不做再平衡"：它**功能上完全正确**，只能靠叶子占用率来测。
线 4 的 G7 在这里栽过一次（当时断言树高，而不做再平衡时树高恰好不变），
所以目标用例断言的是 `order=4 ⇒ 非根叶子至少 2 个键`。

用法：`python scripts/mutation_line5_task3_btree_file.py [前缀 …]`；
`--check` 只核锚点（不动任何字节）。跑完自动还原，跑之前要求被改的源文件在 git 里干净。
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
from mutation_anchors import clean_tree_problem, gate_problems  # --check 严格闸门：去注释/空白后 `new` 必须真的不同（反向 canary 按名字豁免）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable

BTREE = "src/sentidb/index/btree_file.py"
TESTS = "tests/test_btree_file.py"

T_ROUNDTRIP = f"{TESTS}::test_put_get_roundtrip"
T_EMPTY = f"{TESTS}::test_an_empty_tree_answers_empty_and_starts_at_page_zero"
T_REOPEN = f"{TESTS}::test_everything_survives_close_and_reopen"
T_SPLIT = f"{TESTS}::test_a_split_writes_the_parent_back"
T_ROOT = f"{TESTS}::test_a_root_split_changes_the_root_page_id_in_the_header"
T_TRUNC = f"{TESTS}::test_a_truncated_page_file_is_refused_not_half_read"
T_SHORT = f"{TESTS}::test_a_file_shorter_than_the_header_is_never_silently_rebuilt"
T_MISSING = f"{TESTS}::test_a_missing_file_is_not_silently_created"
T_MAGIC = f"{TESTS}::test_a_file_that_is_not_a_tree_is_refused"
T_ORDER = f"{TESTS}::test_opening_with_another_order_is_refused"
T_KEY = f"{TESTS}::test_a_key_must_be_a_non_empty_string_tuple"
T_VALUE = f"{TESTS}::test_a_value_must_be_a_u64_integer"
T_COPY = f"{TESTS}::test_get_hands_out_a_copy_not_the_page"
T_CORRUPT = f"{TESTS}::test_a_page_that_is_corrupt_is_refused_with_its_page_number"
T_OVERFLOW = f"{TESTS}::test_a_key_that_cannot_fit_in_any_page_is_refused"
T_AGREE = f"{TESTS}::test_it_agrees_with_the_in_memory_tree"
T_ALL = f"{TESTS}::test_every_key_and_every_leaf_agrees_with_the_memory_tree"
T_DUP = f"{TESTS}::test_duplicate_values_and_delete_survive_a_reopen"
T_DEGRADE = f"{TESTS}::test_deleting_does_not_degrade_the_tree"
T_DELMISS = f"{TESTS}::test_deleting_a_value_that_is_not_there_returns_false"

_APPEND = ("            if i < len(page.keys) and page.keys[i] == key:\n"
           "                page.values[i].append(value)\n")
_PARENT_WRITE = ("        if len(page.keys) > self.order or over_bytes:\n"
                 "            split = self._split_internal(\n"
                 "                page, lean=over_bytes and i == len(page.keys) - 1)\n"
                 "            if split is not None:\n"
                 "                return split\n"
                 "            self._write_page(page, blob)\n"
                 "            return None\n"
                 "        self._write_page(page, blob)                 # ← 父结点**必须**写回\n"
                 "        return None\n")
_COUNTS_READ = ("            page.values = []\n"
                "            for count in counts:\n"
                "                values = []\n"
                "                for _ in range(count):\n"
                "                    (value,) = _U64.unpack_from(blob, pos)\n"
                "                    pos += _U64.size\n"
                "                    values.append(value)\n"
                "                page.values.append(values)\n")
_MERGE_LEAF = ("        if isinstance(left, _LeafPage):\n"
               "            left.keys.extend(right.keys)\n"
               "            left.values.extend(right.values)\n"
               "            left.next_page = right.next_page\n")
_HEX_NONE = ('    if key is None:\n'
             '        raise ValueError(f"{where} 不能是 None（它不是一个键）")\n')
_EMPTY_KEY = ('        if not key:\n'
              '            raise ValueError(f"{where} 不能是空元组（空键不是谁的身份）")\n')
_INTERNAL_NVALS = ('            if n_vals != 0:\n'
                   '                raise ValueError(f"页 {pid} 是内部结点却有 {n_vals} 个值——页头坏了")\n')
_NOT_LEAF = ('        if kind not in (LEAF, INTERNAL):\n'
             '            raise ValueError(f"页 {pid} 的类型字段是 {kind}，不认识（只认 0=叶子 1=内部）")\n')
_UNKNOWN_VALUE = ('        if value not in page.values[i]:\n'
                  '            # **键在、值不在**：这不是"删掉了"，要如实返回 False。\n'
                  '            # （计划原文这里直接 `page.values[i].remove(value)`，于是 `delete()` 声称\n'
                  '            # 返回 bool，实际对一个不存在的值抛的是 ValueError。）\n'
                  '            return False\n')

#: B01 要删掉的那一句。**必须是它自己的一整行**（`_PARENT_WRITE` 里逐字存在）：
#: 原来这里写的是 `_PARENT_WRITE.replace("        self._write_page(page)  …", "")`，
#: T-l2 把那一行改成 `self._write_page(page, blob)` 之后 —— 这个内层 replace **不再命中**
#: ⇒ 变异体只是多了一行 `# MUTB01` 注释 ⇒ **空转**（语义没变、用例一条都不会红），
#: 而 `--check` 当时只比 `new != old`，注释差异就通过了。**2026-10-31 F3 实测抓到的就是它。**
_PARENT_WRITE_DROP = ("        self._write_page(page, blob)                 "
                     "# ← 父结点**必须**写回\n")

#: B05 的锚点：`_rebalance()` 的**签名 + docstring + `while` 头**。
#:
#: 两处要对上（锚点同步时踩到的）：
#:
#: 1. **从 `def` 那一行起抄**：旧锚点从 docstring **中间**起头，片段里的多行字符串不闭合 ⇒
#:    `strip_code()` 的 tokenize 失败、退化成正则兜底（对注释的判法变粗）。从 `def` 起头 ⇒
#:    片段词法完整、注释真被剥掉，这道闸判的是**代码**。
#: 2. **docstring 正文**：旧锚点抄的是「——当时那条用例断言的是**树高**，而不做再平衡时树高
#:    **恰好不变**，变异体照样绿。」——源码现在把这件事写在**上一句**里（「线 4 的 G7 记过一次
#:    同类事故：那条用例断言的是**树高**，而树高**恰好不变**。），于是旧锚点 0 次命中。
_REBALANCE_HEAD = ('    def _rebalance(self, path: list[int]) -> None:\n'
                   '        """自底向上修欠载：能借就借，借不到就合并。\n'
                   '\n'
                   '        **功能上看不见**——不做它查询结果照样对（路标只是下界，'
                   '删掉一个键只会让下界变松），树会\n'
                   '        退化成"一串几乎空的叶子"。所以它**只能靠叶子占用率**来测：'
                   '`leaf_key_counts()` 是给它准备\n'
                   '        的读数。线 4 的 G7 记过一次同类事故：那条用例断言的是**树高**，'
                   '而树高**恰好不变**。"""\n'
                   '        while len(path) > 1:\n')

# (名字, 文件, 原文, 变异体, 标记, 目标模块, 先跑的用例)
MUTANTS = [
    ("B01 分裂后**不写回父结点**（本进程内全对，重开就断）", BTREE, _PARENT_WRITE,
     _PARENT_WRITE.replace(_PARENT_WRITE_DROP, "")
     .replace("        return None\n", "        return None  # MUTB01\n"),
     "MUTB01", "sentidb.index.btree_file", [T_SPLIT]),

    ("B02 根分裂后不更新文件头（进程内看不见，重开从旧根走）", BTREE,
     "            self.root_page_id = new_root.page_id\n"
     "            self._write_header()\n",
     "            self.root_page_id = new_root.page_id  # MUTB02\n",
     "MUTB02", "sentidb.index.btree_file", [T_ROOT]),

    ("B03 打开时不校验“页数 vs 文件长度”（半截的页文件被读成半棵树）", BTREE,
     "        if got != want:\n",
     "        if False:  # MUTB03\n",
     "MUTB03", "sentidb.index.btree_file", [T_TRUNC]),

    ("B04 叶子分裂把中位键**移动**而不是复制（B 树的做法）", BTREE,
     "        return right.keys[0], right.page_id          # **复制**上去（B+ 树的关键性质）\n",
     "        moved = right.keys.pop(0)  # MUTB04\n"
     "        right.values.pop(0)\n"
     "        self._write_page(right)\n"
     "        return moved, right.page_id\n",
     "MUTB04", "sentidb.index.btree_file", [T_AGREE]),

    ("B05 删除不做再平衡（功能等价——只能靠叶子占用率测）", BTREE,
     _REBALANCE_HEAD,
     # 变异体要保住**功能等价**这个性质（B05 的全部意义就在于此：它只能靠叶子占用率测）。
     # 所以这里**不**用 `return`（那会连 `self._shrink_root()` 一起跳过 ⇒ 变成 B14 那条
     # 「删空后根页号不回 0」，功能上**看得见**）——只把 `while` 的判据换成 `False`：
     # 借/合一次都不做，树照样答得对，只是叶子会一路变空。
     _REBALANCE_HEAD.replace(
         "        while len(path) > 1:\n",
         "        while False:  # MUTB05：删除不做再平衡\n"),
     "MUTB05", "sentidb.index.btree_file", [T_DEGRADE]),

    ("B06 叶子分裂不把左半接到右半（叶子链断在这里）", BTREE,
     "        right.next_page = leaf.next_page\n"
     "        leaf.next_page = right.page_id\n",
     "        right.next_page = leaf.next_page  # MUTB06\n",
     "MUTB06", "sentidb.index.btree_file", [T_AGREE]),

    ("B07 读回时把值铺平（计划原文的 `_regroup`：一个键 20 个值读成 20 个键）", BTREE,
     _COUNTS_READ,
     "            page.values = []  # MUTB07：铺平读回，一项一个值\n"
     "            for _ in range(n_vals):\n"
     "                (value,) = _U64.unpack_from(blob, pos)\n"
     "                pos += _U64.size\n"
     "                page.values.append([value])\n",
     "MUTB07", "sentidb.index.btree_file", [T_DUP]),

    ("B08 `range` 的上界写成闭区间（半开变半闭）", BTREE,
      "                if high is not None and k >= high:\n"
      "                    return out\n",
      "                if high is not None and k > high:  # MUTB08\n"
      "                    return out\n",
     "MUTB08", "sentidb.index.btree_file", [T_AGREE]),

    ("B09 `get` 把页里那份列表直接交出去（调用方一改就改到树）", BTREE,
     "            return list(page.values[i])\n",
     "            return page.values[i]  # MUTB09\n",
     "MUTB09", "sentidb.index.btree_file", [T_COPY]),

    ("B10 重复键只保留最后一个（`voteup_count = 0` 有 368 条的现场）", BTREE,
     _APPEND,
     _APPEND.replace("                page.values[i].append(value)\n",
                     "                page.values[i] = [value]  # MUTB10\n"),
     "MUTB10", "sentidb.index.btree_file", [T_DUP]),

    ("B11 下行用 `bisect_left`（等于路标的键走到左孩子 ⇒ 找不到）", BTREE,
     "            pid = page.children[bisect.bisect_right(page.keys, key)]\n"
     "\n"
     "    def _leaf_for(self, key) -> int:\n",
     "            pid = page.children[bisect.bisect_left(page.keys, key)]  # MUTB11\n"
     "\n"
     "    def _leaf_for(self, key) -> int:\n",
     "MUTB11", "sentidb.index.btree_file", [T_ALL]),

    ("B12 分配页号不写文件头（页数落后于文件长度 ⇒ 重开被拒）", BTREE,
     "        self._npages += 1\n"
     "        self._write_header()\n"
     "        return self._npages\n",
     "        self._npages += 1\n"
     "        return self._npages  # MUTB12\n",
     "MUTB12", "sentidb.index.btree_file", [T_REOPEN]),

    ("B13 叶子合并后不修 `next_page`（叶子链上出现重复的一段）", BTREE,
     _MERGE_LEAF,
     _MERGE_LEAF.replace("            left.next_page = right.next_page\n", "")
     .replace("            left.values.extend(right.values)\n",
              "            left.values.extend(right.values)  # MUTB13：忘了修 next_page\n"),
     "MUTB13", "sentidb.index.btree_file", [T_ALL]),

    ("B14 不缩根（根只剩一个孩子也不降层，删空后根页号不回 0）", BTREE,
     '        """根只剩一个孩子 ⇒ 降一层（否则树会虚高）；根空了 ⇒ 回到空树。"""\n'
     "        while self.root_page_id:\n",
     '        """根只剩一个孩子 ⇒ 降一层（否则树会虚高）；根空了 ⇒ 回到空树。"""\n'
     "        return  # MUTB14\n"
     "        while self.root_page_id:\n",
     "MUTB14", "sentidb.index.btree_file", [T_DELMISS]),

    ("B15 `True/False` 当值收下（`isinstance(True, int)` 为真）", BTREE,
     "    if isinstance(value, bool) or not isinstance(value, int):\n",
     "    if not isinstance(value, int):  # MUTB15\n",
     "MUTB15", "sentidb.index.btree_file", [T_VALUE]),

    ("B16 `None` 不单独判（落到类型校验，报错说的是别的事——仓库规矩第 2 条）", BTREE,
     _HEX_NONE,
     _HEX_NONE.replace("    if key is None:", "    if key is None and False:  # MUTB16"),
     "MUTB16", "sentidb.index.btree_file", [T_KEY]),

    ("B17 不校验“值总数 == 逐键计数之和”（坏页被读成一串错位的值）", BTREE,
     "            if sum(counts) != n_vals:\n",
     "            if False:  # MUTB17\n",
     "MUTB17", "sentidb.index.btree_file", [T_CORRUPT]),

    ("B18 不校验页头里的键数（n 可以超过 order）", BTREE,
     "        if n > self.order:\n",
     "        if False:  # MUTB18\n",
     "MUTB18", "sentidb.index.btree_file", [T_CORRUPT]),

    ("B19 不认识的页类型兜底成叶子（坏页照字节解 ⇒ 可能返回**错答案**而不是报错）", BTREE,
     _NOT_LEAF,
     "        if kind not in (LEAF, INTERNAL):  # MUTB19：不认识的类型兜底成叶子\n"
     "            kind = LEAF\n",
     "MUTB19", "sentidb.index.btree_file", [T_CORRUPT]),

    ("B20 打开时不校验 order（换个 order 也能读这棵树）", BTREE,
     "        if order != self.order:\n",
     "        if False:  # MUTB20\n",
     "MUTB20", "sentidb.index.btree_file", [T_ORDER]),

    ("B21 文件不存在时“顺手建一个空的”（拼错的路径变成空索引）", BTREE,
     "            if not os.path.exists(self.path):\n",
     "            if False:  # MUTB21\n",
     "MUTB21", "sentidb.index.btree_file", [T_MISSING]),

    ("B22 空元组当键收下", BTREE, _EMPTY_KEY,
     _EMPTY_KEY.replace("        if not key:", "        if False:  # MUTB22"),
     "MUTB22", "sentidb.index.btree_file", [T_KEY]),

    ("B23 键的元素不做类型校验（非字符串元素也能当键）", BTREE,
     "        if all(isinstance(part, str) for part in key):\n",
     "        if True:  # MUTB23\n",
     "MUTB23", "sentidb.index.btree_file", [T_KEY]),

    ("B24 不校验“内部结点不该有值”", BTREE, _INTERNAL_NVALS,
     _INTERNAL_NVALS.replace("            if n_vals != 0:",
                             "            if False:  # MUTB24"),
     "MUTB24", "sentidb.index.btree_file", [T_CORRUPT]),

    ("B25 页面溢出照写（后面每一页的偏移整体错位）", BTREE,
     "        if len(blob) > PAGE_SIZE:\n",
     "        if False:  # MUTB25\n",
     "MUTB25", "sentidb.index.btree_file", [T_OVERFLOW]),

    ("B26 删一个不存在的值（计划原文的写法：`list.remove` 抛 ValueError）", BTREE,
     _UNKNOWN_VALUE,
     _UNKNOWN_VALUE.replace("        if value not in page.values[i]:",
                            "        if False:  # MUTB26：计划原文的写法"),
     "MUTB26", "sentidb.index.btree_file", [T_DELMISS]),

    ("B27 `_find` 只看插入位置、不比键是否相等（删到隔壁的键）", BTREE,
     "            return (i < len(page.keys) and page.keys[i] == key), path\n",
     "            return (i < len(page.keys)), path  # MUTB27\n",
     "MUTB27", "sentidb.index.btree_file", [T_DELMISS]),

    ("B28 `range` 恒返回空（**计划那条区间断言是空转**：两个空列表相等）", BTREE,
     '        high = _check_key(high, where="范围上界的键")\n'
     "        out: list = []\n",
     '        high = _check_key(high, where="范围上界的键")\n'
     "        return []  # MUTB28：范围查询恒返回空\n"
     "        out: list = []\n",
     "MUTB28", "sentidb.index.btree_file", [T_AGREE, T_REOPEN]),
]

#: 反向 canary：**空变异**（只加一句注释，语义一个字不改）——它们必须活下来
REVERSE = [
    ("R01 空变异（`_check_key` 上方只加注释）", BTREE,
     "def _check_key(key, *, where: str) -> tuple:\n",
     "# MUTR01 反向 canary：这一行什么都不改\n"
     "def _check_key(key, *, where: str) -> tuple:\n",
     "MUTR01", "sentidb.index.btree_file", [T_KEY, T_COPY]),

    ("R02 空变异（`close` 上方只加注释）", BTREE,
     "    def close(self) -> None:\n",
     "    # MUTR02 反向 canary：这一行什么都不改\n"
     "    def close(self) -> None:\n",
     "MUTR02", "sentidb.index.btree_file", [T_ROUNDTRIP, T_REOPEN]),
]


def _run(command, timeout=1800):
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def _read(path: str) -> str:
    """不做换行翻译地读（`newline=""`）——写回去的只有锚点那几个字节不同（G94 的教训）。"""
    return io.open(path, encoding="utf-8", newline="").read()


def _collected_ok(stdout: str) -> bool:
    if "no tests ran" in stdout:
        return False
    return re.search(r"\d+ (passed|failed)", stdout) is not None


def _apply(item):
    name, relative, old, new, _marker, _module, _tests = item
    path = os.path.join(ROOT, relative)
    original = _read(path)
    newline = "\r\n" if "\r\n" in original else "\n"
    normalized = original.replace("\r\n", "\n")      # 锚点按 `\n` 写，匹配前先规整
    if normalized.count(old) != 1:
        raise AssertionError(f"{name}: 锚点在原文里出现 {normalized.count(old)} 次")
    mutated = normalized.replace(old, new)
    assert mutated != normalized, f"{name}: 变异没有改动任何字节"
    io.open(path, "w", encoding="utf-8", newline="").write(mutated.replace("\n", newline))
    return path, original


def _node_id(failed_line: str) -> str:
    """pytest 的 FAILED 行 → 节点 id（去掉后面那段 ` - AssertionError: …`）。

    **这里不能写一个像路径的例子**（写了的话 `scripts/check_doc_references.py` 会把它
    当成一处悬空引用）：所以这里只用文字描述格式。
    """
    return failed_line.split(" ", 1)[1].split(" - ")[0].strip()


def _baseline_red(path, original, real_failures) -> set:
    """这些用例在**还原后**的树上还红不红？还红的那几条不算这个变异杀的。"""
    node_ids = [_node_id(line) for line in real_failures]
    io.open(path, "w", encoding="utf-8", newline="").write(original)
    baseline = _run([PY, "-m", "pytest", "-q", *node_ids])
    return {_node_id(line) for line in baseline.stdout.splitlines()
            if line.startswith("FAILED")}


def _canary(module, marker):
    """G66 的读数：加载到的模块**真的带着这处变异**，而且来自工作区的 `src`。"""
    code = (
        "import inspect\n"
        f"import {module} as mod\n"
        "source = inspect.getsource(mod)\n"
        f"assert {marker!r} in source, 'MUTANT NOT LOADED'\n"
        "import sentidb\n"
        "print(sentidb.__file__)\n"
    )
    return _run([PY, "-c", code], timeout=120)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--check":           # 只查锚点（不动任何字节）
        for item in MUTANTS + REVERSE:
            name, relative, old, new, _marker, _module, _tests = item
            text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
            count = text.count(old)
            print(f"{'OK ' if count == 1 and not gate_problems(name, old, new) else 'BAD'} {name}: 锚点 {count} 次、"
                  f"变异{'有' if not gate_problems(name, old, new) else '**没有**'}改动")
        # **闸门必须会失败**（2026-10-01）：锚点过期/歧义、或变异等于原文（等价变异），
        # 一律非零退出。原先这里只打印不失败 —— 一个不会失败的闸门等于没有闸门。
        problems = [it[0] for it in MUTANTS + REVERSE
                    if _read(os.path.join(ROOT, it[1])).replace("\r\n", "\n").count(it[2]) != 1
                    or it[3] == it[2]
                    or gate_problems(it[0], it[2], it[3])]
        if problems:
            print(f"\n!! {len(problems)} 条锚点有问题：{problems}")
            raise SystemExit(1)
        return

    files = sorted({item[1] for item in MUTANTS + REVERSE})
    problem = clean_tree_problem(_run, files, phase="before")
    assert problem is None, problem
    wanted = sys.argv[1:]
    selected = [item for item in MUTANTS + REVERSE
                if not wanted or any(item[0].startswith(prefix) for prefix in wanted)]
    for item in selected:
        name, relative, old, _new, _marker, _module, _tests = item
        text = _read(os.path.join(ROOT, relative)).replace("\r\n", "\n")
        assert text.count(old) == 1, f"{name}: 锚点在 {relative} 里出现 {text.count(old)} 次"

    results = []
    for item in selected:
        name, _relative, _old, _new, marker, module, tests = item
        path, original = _apply(item)
        try:
            loaded = _canary(module, marker)
            ok = loaded.returncode == 0 and os.path.join("src", "sentidb") in loaded.stdout
            if not ok:
                results.append((name, "CANARY-FAILED", loaded.stdout + loaded.stderr))
                print(f"[CANARY-FAILED] {name}\n{loaded.stdout}{loaded.stderr}")
                continue
            target = _run([PY, "-m", "pytest", "-q", *tests])
            if not _collected_ok(target.stdout):
                results.append((name, "HARNESS-ERROR", target.stdout[-500:]))
                print(f"[HARNESS-ERROR] {name}\n{target.stdout[-800:]}")
                continue
            killed = target.returncode != 0
            scope, tail = "目标用例", target.stdout
            if not killed:
                # 目标用例没杀 ⇒ 用**全量**再确认一次（免得把"杀它的用例在别的文件"误报成存活）
                full = _run([PY, "-m", "pytest", "-q"])
                if not _collected_ok(full.stdout):
                    results.append((name, "HARNESS-ERROR", full.stdout[-500:]))
                    continue
                real = [line for line in full.stdout.splitlines() if line.startswith("FAILED")]
                # **假杀防线**：全量里红的用例，先在**还原后**的树上再跑一遍——还原后也红的
                # 与本变异无关（Task 2 期间 R02 就被 `test_doc_references.py` 假杀过一次）。
                if real:
                    base_red = _baseline_red(path, original, real)
                    real = [line for line in real if _node_id(line) not in base_red]
                killed, scope = bool(real), "全量"
                tail = "\n".join(real) or full.stdout
            dead = [line for line in tail.splitlines() if line.startswith("FAILED")]
            results.append((name, "DEAD" if killed else "SURVIVED",
                            f"[{scope}] " + ("; ".join(dead[:3]) or tail.strip().splitlines()[-1])))
            print(f"[{'DEAD' if killed else 'SURVIVED'}] {name} ({scope}) "
                  f"loaded={loaded.stdout.strip()}")
        finally:
            io.open(path, "w", encoding="utf-8", newline="").write(original)

    print("\n==== 汇总 ====")
    for name, verdict, detail in results:
        print(f"{verdict:14} {name}\n               {detail}")
    dead = sum(1 for item in results if item[1] == "DEAD")
    print(f"\n杀掉 {dead} / {len(results)}（其中 {len(REVERSE)} 条反向 canary 必须存活）")

    problem = clean_tree_problem(_run, files, phase="after")
    assert problem is None, problem


if __name__ == "__main__":
    main()
