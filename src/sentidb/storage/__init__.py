"""SentiDB 存储层：磁盘是事实来源，索引 / 事件树 / CSR 都是可从磁盘重建的派生结构。

## 这里只剩"段文件"这一件事

C 批把老"文档库"引擎的存储层删掉之后，这个包只保留多模型库真正用到的段格式：
行段（`row_segment.py` + 块级压缩的 `row_blocks.py`）、边段（`graph_segment.py`）、
CSR（`csr.py`）、列存（`columnar.py`）、单写者锁（`lockfile.py`），
以及段类型与错误类型（`segment_kind.py`）。
老引擎的 `engine`、`segment_store`、`segments`、`catalog`、`compaction`、`doc_store`、
`segment_search`、`background`、`migrate` 已随旧线一起移除。

## 为什么**没有**一个 `VectorSegment` 类（2026-11-29 删除）

它曾经在（那个 273 行的 `VectorSegment` 类），但**生产路径一次都没用过它**：向量段的读写
在引擎里（`src/sentidb/multimodel.py` 的 `_vec_of()` 定长打包、`_append_vector()` 追加、
`_vector_at_row()` 按行号定位），死行表还在提交点里。于是同一个磁盘格式有了两份实现，
而**生产在用的那一份没有专属用例**——被删掉的那批用例测的是另一份。

删除时的裁定：**格式的唯一实现留在引擎里**，这个包不再导出任何向量段类。
理由与 `multimodel.py` 的 docstring 同一条——"同一事实只有一处权威"；两份实现对得上时
看不出差别，对不上时表现成"读出来的向量是别人的"而不报错。

这一包**不做 re-export**：调用点一律写 `storage.row_segment.RowSegment` 这样的全名。
"""
