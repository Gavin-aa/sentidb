"""连接执行（**SQLite 那一版**）：谓词文本 → 拼 SQL → 交给 SQLite。

## 它为什么从 `join.py` 搬到了这里

`join.py` 现在是**自研引擎那一版**：谓词以 **AST** 进来、每张表的取数走
`relational/executor.execute`、连接自己做。它**不再有 `where_sql`**——
理由是 spec §1.2（"同一件事两份表示"）：留着 SQL 文本就是留着第二份权威，
而两份之间没有机制决定谁说了算。评审第 ⑨ 条就是这个病的现场。

但这一份实现**没有删**：`tests/test_join.py` 仍然拿它当 SQLite 那一版的对照
（真值是 SQLite 自己算的，不是另一条代码路径算的），它要的正是"拼 SQL 交给 SQLite"。
所以它只是**搬到了自己的模块里**：

* `join.plan_join` —— 共用（连接顺序与估算，与哪条执行路无关，两套表名都认）；
* `sqlite_join.execute_join` —— SQLite 这一条执行路（本模块）；
* `join.execute_join` —— 自研引擎那一条。

**两份 `execute_join` 这是刻意留下的重名**（调用方从模块名就能看出自己在哪条路上），
而**谓词只有一份表示**：自研那一路只收 AST，SQL 这一路只收文本，两者之间没有自动转换
——一个"能渲染、另一个执行不了"的窗口因此不存在（要跨过来就得显式写一遍 AST）。

## 支持到什么程度（**这里是明说的限制，不是巧合**）

* **`where_sql` 必须是合取**（顶层只有 `AND`）。出现顶层 `OR` 时**当场报中文错**，
  不静默按 `AND` 拆：`a AND b OR c` 拆成两段分别过滤会**少返回行**
  （`c` 为真而 `a` 为假的行会被第一段丢掉）。自研那一版**没有这条限制**（它收 AST，
  `Or`/`Not` 由 `executor` 逐行判定）。
* **谓词里的列必须限定表名**（或 `aliases` 里显式声明的别名）。不接受裸列名：
  裸列名要靠猜是哪张表，而 `voteup_count` 在 `answers` 与 `users` 上**都有**——
  猜错的表现是"查询跑得通、结果少了几行"。
* **投影必须显式给 `select`，默认只取基表主键**。`SELECT *` 的连接结果里
  `answers.created_at` 与 `questions.created_at`、`answers.voteup_count` 与
  `users.voteup_count` 都重名，把它们糊进一个 dict 就是**静默丢列**。
* **字面量只走位置参数 `?`**（Named 参数当场报错）。参数按片段**切开**跟着片段走：
  谓词被推到不同的步骤上时，`?` 的顺序会变，整包传下去必然错位。
* **连接键里的 NULL 直接丢掉**：SQL 的 `=` 对 NULL 是 unknown，`JOIN ON a = b` 不匹配 NULL；
  Python 的 `None == None` 却是 `True`——不丢就会**多返回行**。
* **跨亲和性（affinity）的连接键拒绝执行**（见 `join._check_affinity`）。
* `IN (…)` 一次绑 `chunk_size` 个键（默认 800）。
* **不做**：OR/非等值连接、自连接、子查询、`ORDER BY`/聚合下推、基于列级统计的基数估计。
"""
from __future__ import annotations

import re

from sentidb.relational import schema
from sentidb.relational.join import _tables_of, plan_join

#: `IN (…)` 一次绑多少个键。**不是**为了快，是为了一行键都不会因为变量数超限而丢：
#: `SQLITE_MAX_VARIABLE_NUMBER` 在 SQLite 3.32 之前是 999，取 800 两边都安全。
_DEFAULT_CHUNK = 800


def execute_join(store, *, base: str, joins: list[tuple[str, str, str]],
                 where_sql: str | None = None, params=(), select=None,
                 aliases: dict | None = None,
                 chunk_size: int = _DEFAULT_CHUNK):
    """按 `plan_join` 的顺序做嵌套循环连接，返回**按 `select` 投影**后的行。

    参数：

    * `where_sql`：只写谓词，不带 `WHERE`；列要限定表名（或 `aliases` 里的别名）；
      只支持合取（顶层 `AND`）。它被**按片段切开**，每条片段推到"它引用的最后一张表"
      那一步——只引用第一步那张表的片段因此在**连接之前**就应用了。
    * `params`：位置参数，按片段切开跟着走（不下推时顺序与原文一致）。
    * `select`：`None` ⇒ 基表主键；否则是 `"表.列"` / `"列"` 的列表，或
      `(输出名, "表.列")` 的列表。不限定表名的列只有在**唯一**时才被接受。
    * `aliases`：`{别名: 表名}`，让调用方在 `where_sql` 里用短名。
    * `chunk_size`：`IN (…)` 一次绑多少个键（见模块 docstring）。

    **本函数不校验正确性**——真值校验在测试里，用的是 **SQLite 自己算的结果**
    （拿自己的另一条路当真值，只能证明两条路一样错）。
    """
    aliases = dict(aliases or {})
    if isinstance(params, dict):
        raise ValueError("本执行器只支持位置参数 `?`：具名参数在片段被切开后无法按序对齐")
    tables = _tables_of(base, joins)
    for alias, table in aliases.items():
        if table not in tables:
            raise ValueError(
                f"别名 {alias!r} 指向的 {table!r} 不参与这次连接（参与的是：{', '.join(tables)}）")

    conjuncts = _split_conjuncts(where_sql)
    frag_params = _split_params(conjuncts, tuple(params))
    names = {t: (t, *(a for a, tab in aliases.items() if tab == t)) for t in tables}

    n_rows = {t: _count(store, t) for t in tables}
    # 选择性**数出来**，不估：这个规模下数一遍比估一遍便宜，而估错的计划就是错的
    # （planner 的模型对"输入是错的"没有任何防御）。
    local = {t: [] for t in tables}
    for frag, fparams in zip(conjuncts, frag_params):
        refs = _refs_of(frag, names)
        if len(refs) == 1:
            local[refs[0]].append((frag, fparams))
    sel, pushed = {}, {}
    for t in tables:
        if local[t]:
            cond = " AND ".join(f for f, _ in local[t])
            p = tuple(v for _, fp in local[t] for v in fp)
            sel[t] = _count(store, t, cond, p) / n_rows[t]
        else:
            sel[t] = 1.0

    # 先按选择性定顺序，再按顺序把片段派到"它引用的最后一张表"那一步
    # （派到**最后**一张：那一步之前，片段里引用的表都还没齐）。
    # 两次 `plan_join` 的输入完全一样，所以顺序必然一样（下面 assert 兜住这一点）。
    order = plan_join(base, joins, n_rows=n_rows, selectivity=sel).steps
    position = {s.table: i for i, s in enumerate(order)}
    by_step = {s.table: [] for s in order}
    for frag, fparams in zip(conjuncts, frag_params):
        refs = _refs_of(frag, names)
        by_step[max(refs, key=lambda t: position[t])].append((frag, fparams))
    pushed = {t: tuple(f for f, _ in items) for t, items in by_step.items() if items}
    plan = plan_join(base, joins, n_rows=n_rows, selectivity=sel, pushed=pushed)
    assert [s.table for s in plan.steps] == [s.table for s in order], (
        "同一个输入给出了两个连接顺序——计划不是确定性的")

    where_of = {t: (" AND ".join(f for f, _ in items) or None)
                for t, items in by_step.items()}
    params_of = {t: tuple(v for _, fp in items for v in fp)
                 for t, items in by_step.items()}

    # ---- 执行：第一步带自己的全部谓词扫基表 ----
    first = plan.steps[0].table
    rows = _scan(store, first, where_of[first], params_of[first])
    for step in plan.steps[1:]:
        own_col, src_table, other_col = step.on
        keys = []
        seen = set()
        for row in rows:
            value = row[f"{src_table}.{other_col}"]
            if value is None:          # SQL 的 `=` 不匹配 NULL；Python 的 == 会
                continue
            if value not in seen:
                seen.add(value)
                keys.append(value)
        if not keys:
            rows = []
            break
        where = where_of[step.table]
        index: dict = {}
        for chunk in _chunks(keys, chunk_size):
            marks = ", ".join("?" * len(chunk))
            conds = [f"{step.table}.{own_col} IN ({marks})"]
            if where:
                conds.insert(0, where)
            p = params_of[step.table] + tuple(chunk)
            for raw in store.execute(
                    f"SELECT * FROM {step.table} WHERE {' AND '.join(conds)}", p):
                row = _qualify(step.table, raw)
                index.setdefault(row[f"{step.table}.{own_col}"], []).append(row)
        joined = []
        for left in rows:
            for right in index.get(left[f"{src_table}.{other_col}"], ()):
                joined.append({**left, **right})
        rows = joined
        if not rows:
            break

    cols = _resolve_select(select, base, [s.table for s in plan.steps])
    return _SqliteJoinResult([{name: row[key] for name, key in cols} for row in rows], plan)


class _SqliteJoinResult(list):
    """SQLite 那一版的连接结果：`list` + **真的执行了的**计划。

    自研那一版（`join.JoinResult`）另带 `order` / `fetches`（取数次数），因为它的取数
    次数是可读的（`MultiModelStore.row_reads`）。SQLite 这一路没有等价的计数器，
    **不假装有**：给它一个恒为 0 的 `fetches` 只会让判据量到一个假的量。
    """

    def __init__(self, rows, plan) -> None:
        super().__init__(rows)
        self.plan = plan


# ---------------------------------------------------------------- 谓词切分

def _split_conjuncts(where_sql: str | None) -> list[str]:
    """按**顶层** `AND` 切开；顶层出现 `OR` 当场报错（见模块 docstring）。

    顶层 = 不在括号里、不在字符串字面量里。`'a AND b'` 那种字面量会被正确跳过——
    按字符扫而不是 `str.split(" AND ")`，正是为了这一条。
    """
    if where_sql is None or not where_sql.strip():
        return []
    text = where_sql
    frags, start, depth, quote = [], 0, 0, None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError(f"谓词里的括号不配对：{where_sql!r}")
        elif depth == 0 and (ch.isalpha() or ch == "_"):
            word = re.match(r"[A-Za-z_]+", text[i:]).group(0)
            before = text[i - 1] if i else " "
            keyword = word.upper()
            if not before.isalnum() and before != "." and keyword in ("AND", "OR"):
                if keyword == "OR":
                    raise ValueError(
                        "谓词里有顶层 OR，本执行器只支持合取（顶层 AND）："
                        "OR 的两支可能落在不同的表上，按 AND 拆开分别过滤会**少返回行**，"
                        "而'连接之后再筛'正是本模块要避免的。要 OR 请用自研执行器"
                        "（`relational/join.execute_join`，它收 AST）或把它交给 SQLite")
                frag = text[start:i].strip()
                if not frag:
                    raise ValueError(f"谓词里有空的合取片段：{where_sql!r}")
                frags.append(frag)
                start = i + len(word)
            i += len(word)
            continue
        i += 1
    if quote:
        raise ValueError(f"谓词里的引号不配对：{where_sql!r}")
    if depth:
        raise ValueError(f"谓词里的括号不配对：{where_sql!r}")
    tail = text[start:].strip()
    if not tail:
        raise ValueError(f"谓词以 AND/OR 结尾：{where_sql!r}")
    frags.append(tail)
    return frags


def _count_params(frag: str) -> int:
    """这个片段里有几个 `?`（跳过字符串字面量里的）。"""
    count, quote, i = 0, None, 0
    while i < len(frag):
        ch = frag[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "?":
            count += 1
        i += 1
    return count


def _split_params(conjuncts: list[str], params: tuple) -> list[tuple]:
    """把位置参数**按片段切开**：谓词被推到不同的步骤上，`?` 的顺序就变了，
    整包传下去必然错位（错位不会报错，只会把两个值换着用）。"""
    counts = [_count_params(f) for f in conjuncts]
    if sum(counts) != len(params):
        raise ValueError(
            f"谓词里有 {sum(counts)} 个 `?`，收到 {len(params)} 个参数："
            "数量对不上时 SQLite 会报错，但片段被切开之后错位是可以静默发生的")
    out, at = [], 0
    for n in counts:
        out.append(tuple(params[at:at + n]))
        at += n
    return out


def _refs_of(frag: str, names: dict) -> list[str]:
    """这条片段引用了哪些表（用**限定的列名**判定）。一条都不引用就地报错。"""
    refs = [t for t, ns in names.items()
            if any(re.search(rf"(?<![\w.]){re.escape(n)}\s*\.", frag) for n in ns)]
    if not refs:
        raise ValueError(
            f"谓词片段 {frag!r} 没有用表名限定任何列。本执行器不接受裸列名："
            "裸列名要靠猜是哪张表，而 `voteup_count` 在 `answers` 与 `users` 上都有——"
            "猜错的表现是'查询跑得通、结果少了几行'")
    return refs


# ---------------------------------------------------------------- 取数与投影

def _count(store, table: str, cond: str | None = None, params=()) -> int:
    sql = f"SELECT COUNT(*) FROM {table}"
    if cond:
        sql += f" WHERE {cond}"
    return store.execute(sql, params).fetchone()[0]


def _scan(store, table: str, where: str | None, params) -> list[dict]:
    sql = f"SELECT * FROM {table}"
    if where:
        sql += f" WHERE {where}"
    return [_qualify(table, r) for r in store.execute(sql, params)]


def _qualify(table: str, raw) -> dict:
    """一行 SQLite 行 → `{"表.列": 值}`。

    **必须限定**：连接结果里 `answers.voteup_count` 与 `users.voteup_count` 同名，
    不限定就是后一张表把前一张表的列**静默盖掉**。
    """
    return {f"{table}.{k}": v for k, v in dict(raw).items()}


def _chunks(keys: list, size: int):
    if size <= 0:
        raise ValueError(f"chunk_size 必须是正整数，收到 {size!r}")
    for at in range(0, len(keys), size):
        yield keys[at:at + size]


def _resolve_select(select, base: str, resolved: list[str]) -> list[tuple[str, str]]:
    """→ `[(输出名, "表.列")]`。默认只取基表主键（签名就只承诺这一条窄路）。"""
    if select is None:
        specs = [(None, f"{base}.{c}") for c in schema.PRIMARY_KEYS[base]]
    else:
        if isinstance(select, str):
            select = [select]
        specs = []
        for item in select:
            if isinstance(item, tuple):
                if len(item) != 2:
                    raise ValueError(
                        f"select 的每一项要么是 '表.列'，要么是 (输出名, '表.列')，收到 {item!r}")
                specs.append((item[0], item[1]))
            else:
                specs.append((None, item))
    out = []
    for name, spec in specs:
        table, column = _split_column(spec, resolved)
        out.append((name or column, f"{table}.{column}"))
    return out


def _split_column(spec: str, resolved: list[str]) -> tuple[str, str]:
    if "." in spec:
        table, column = spec.split(".", 1)
        if table not in resolved:
            raise ValueError(
                f"投影 {spec!r} 里的表 {table!r} 不参与这次连接"
                f"（参与的是：{', '.join(resolved)}）")
        schema.column_type(table, column)
        return table, column
    holders = [t for t in resolved if spec in schema.TABLES[t]]
    if not holders:
        raise ValueError(
            f"投影 {spec!r}：参与连接的表里都没有这一列（{', '.join(resolved)}）")
    if len(holders) > 1:
        raise ValueError(
            f"投影 {spec!r} 在 {', '.join(holders)} 上都有——请写成 '表.列'"
            "（或 (输出名, '表.列')）：重名时不猜，猜错就是静默取错列")
    return holders[0], spec
