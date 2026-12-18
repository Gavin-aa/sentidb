"""关系面现行实现：自研执行器、连接、投影与声明式模式。

生产查询走 `executor` / `join` 的集合与宽表执行，读 `MultiModelStore` 的行投影；
`storage/graph_segment` 等向量/边结构属于多模型库，不是 SQLite 关系库。
`sqlite_join.py` / `store.py` 仅保留给离线导出与测试对拍（SQLite 真值），不是生产承载。
谓词层 `predicate` 保持自包含、不反向 import 本包。历史 B+ 树对照脚本已随旧线删除；
现行持久化索引是 `src/sentidb/index/btree_file.py`。
"""
