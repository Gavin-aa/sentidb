"""关系库的打开、建表与事务。

为什么用 SQLite 而不是自研关系引擎：连接、事务、B+ 树都有成熟实现，重造它们的时间
应该花在理解与对照上。**但索引那一块自己造一遍**（`sentidb.index.btree`，Task 4），
因为"索引怎么工作"是这门课唯一不能外包的东西——而且造完可以和 SQLite 的索引做受控对照
（旧线的那组索引对比实验，Task 5；脚本已随 C 批删除）。

三条刻意的选择，各自的理由写在下面对应的位置：`PRAGMA foreign_keys`（为什么必须真开）、
`journal_mode = WAL`（为什么不是默认的 delete）、以及 `explain()` 的"必须换新连接"警告。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from sentidb.relational import schema


class RelationalStore:
    """一个 SQLite 连接的包装。**不是连接池**：本项目的并发模型是单写者。"""

    def __init__(self, path: str | Path, timeout: float = 5.0) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # `timeout` 是**等锁**的秒数（SQLite 的 busy handler），不是查询超时：
        # 别人持有写锁时，本连接是"等一会儿再试"还是"当场报 database is locked"，
        # 由这个数决定。默认 5.0 是 sqlite3 的默认值（写出来是为了让它可被看见、可被传参，
        # 而不是埋在库的默认参数里——`tests/test_relational_tx.py` 的并发用例要用它）。
        self._con = sqlite3.connect(self.path, timeout=timeout)
        # 外键**默认是关的**（SQLite 为了向后兼容），而且**每个连接都要重开一次**——
        # 这是一条连接级 PRAGMA，不是库级设置。忘了它的表现不是报错，是约束静默失效：
        # 悬空边照样入库，要等到某次 JOIN 少了几行才有人发现。
        self._con.execute("PRAGMA foreign_keys = ON")
        # WAL：与线 3 的爬虫状态库同一个理由——崩在写一半不是一个坏文件。
        # 另外它让"读连接不被写事务挡住"，本线的对照实验要一边计时一边写。
        self._con.execute("PRAGMA journal_mode = WAL")
        self._con.row_factory = sqlite3.Row

    # ---- 生命周期 ----
    def create_schema(self) -> None:
        """按 `schema.TABLES` 建表。**可重复调用**（`IF NOT EXISTS`）。"""
        for table, columns in schema.TABLES.items():
            # 列全是裸类型（主键/唯一/外键在 schema 里单独声明），所以这里能把三段
            # 直接拼起来——模式只有一处真值，建表语句是**推导**出来的，不是手写的。
            parts = [f"{c} {t}" for c, t in columns.items()]
            if table in schema.PRIMARY_KEYS:
                parts.append(f"PRIMARY KEY ({', '.join(schema.PRIMARY_KEYS[table])})")
            for uq in schema.UNIQUES.get(table, ()):
                parts.append(f"UNIQUE ({', '.join(uq)})")
            for column, ref_table, ref_column in schema.FOREIGN_KEYS.get(table, ()):
                # 表级 FOREIGN KEY 而不是列上的 `REFERENCES`：两者在 SQLite 里等价，
                # 但表级写法让"这张表引用了谁"在一处成块出现，好核对。
                parts.append(
                    f"FOREIGN KEY ({column}) REFERENCES {ref_table}({ref_column})")
            self._con.execute(
                f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(parts)})")
        for name, (table, cols, _reason) in schema.INDEXES.items():
            self._con.execute(
                f"CREATE INDEX IF NOT EXISTS {name} ON {table}({', '.join(cols)})")
        self._con.commit()

    def execute(self, sql: str, params=()):
        return self._con.execute(sql, params)

    def executemany(self, sql: str, rows):
        return self._con.executemany(sql, rows)

    def commit(self) -> None:
        self._con.commit()

    def rollback(self) -> None:
        self._con.rollback()

    # ---- 事务 ----
    def transaction(self):
        """上下文管理器：正常退出提交，异常回滚。

        为什么需要它：跨表写入（插一条回答 = 插 answers + 更新 questions 计数 +
        更新 users 计数）**必须要么全成要么全不成**。SQLite 默认的隐式事务在
        Python 层的异常下不会自动回滚，所以显式包一层。
        """
        return _Tx(self)

    # ---- 自省 ----
    def explain(self, sql: str, params=()) -> list[str]:
        """返回 `EXPLAIN QUERY PLAN` 的计划行（去掉 SQLite 的内部编号，只留人读的）。

        **注意：必须在 schema 变更之后新建连接才准。** 实测在同一个连接里
        `DROP INDEX` 之后再 EXPLAIN，它仍会印 `SEARCH USING INDEX`——
        而计时显示慢了 59.5×，说明索引确实没了。计划是陈旧的。

        另一条同样重要：`EXPLAIN QUERY PLAN` **不执行**查询。所以本方法拿到的是
        "优化器打算怎么做"，而不是"执行器实际做了什么"——本线所有关于索引的断言都靠
        这两者的差来抓（计划说用了索引 + 计时说没快 ⇒ 抓到了假计划）。
        """
        return [row[-1] for row in self._con.execute("EXPLAIN QUERY PLAN " + sql, params)]

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "RelationalStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class _Tx:
    """`with store.transaction(): ...` 的实现。异常时回滚，正常时提交。

    `__exit__` 返回 `False`（**不吞异常**）：事务的职责是把半截写入撤掉，
    不是替调用方决定这个异常要不要紧。吞掉它会让"载入器跳到第 37 个文件时炸了"
    变成"载入成功，但少了一半数据"。
    """

    def __init__(self, store: RelationalStore) -> None:
        self._store = store

    def __enter__(self) -> RelationalStore:
        # `BEGIN IMMEDIATE` 而不是裸 `BEGIN`（裸 BEGIN = 延迟取锁）：写意图在**进入事务那一刻**
        # 就声明，而不是等到第一条 UPDATE 才去抢写锁。
        #
        # 为什么这点是本质的：事务里典型的一段是"读汇总 → 加一 → 写回"。延迟取锁时，
        # READ 先把快照定在旧值上，等 UPDATE 才发现别人已经提交过 ⇒ SQLite 报
        # `database is locked`（WAL 下的 SQLITE_BUSY_SNAPSHOT）。调用方拿到的是
        # **读过旧值之后的失败**：要么重试要么整段作废，而"读到旧值 → 写回旧值+1"这条
        # 静默丢失更新的路必须靠写锁先于读来堵。IMMEDIATE 让第二个写者在 BEGIN 处等，
        # 等到了才读——它读到的必然是前一个写者提交后的值。
        self._store.execute("BEGIN IMMEDIATE")
        return self._store

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self._store.commit()
        else:
            self._store.rollback()
        return False
