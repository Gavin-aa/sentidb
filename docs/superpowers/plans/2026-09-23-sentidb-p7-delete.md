# SentiDB P7 实现计划：墓碑删除与不可变更新

> 设计与理由见 spec §14。逐任务执行：实现者子代理实现 + 测试，独立审查复核。

**Goal:** 补上数据库的删除/更新语义，且**不动摇既有不变量**：段文件与 doc_id 不变、崩溃恢复模型一致、
派生结构（检索索引、事件树、doc→event 视图）在删除后按需重建并跳过墓碑。

**核心原则：** 删除 = 追加一条墓碑记录 + 派生结构标脏；更新 = 追新版本 + 墓碑旧版本（copy-on-write）。

---

## Task 1: 墓碑日志 `src/sentidb/storage/tombstones.py`

**接口（精确）：**

```python
class TombstoneLog:
    def __init__(self, path: str | Path) -> None
    def append(self, doc_id: int) -> bool        # 已存在 → False（幂等）；非法（<0 或非 int）→ ValueError
    def __contains__(self, doc_id: int) -> bool
    def __len__(self) -> int
    def deleted_ids(self) -> list[int]           # 升序
    def close(self) -> None                      # + context manager；关闭后操作 → ValueError("墓碑日志已关闭")
    def sync() -> None                           # flush + fsync
    @property
    def repaired_partial_record(self) -> bool    # 打开时是否截断过半条记录
```

**要求：** 每条 8 字节小端 int64；追加后 flush；打开时长度不是 8 的倍数 → 截断尾巴并置
`repaired_partial_record=True`；内存中维护 `set[int]` 以支持 O(1) `in`；重开后墓碑集合一致。

**测试（`tests/test_tombstones.py`）：** 追加/包含/计数/升序列表；重复追加幂等且不写第二遍
（用文件长度断言）；重开持久化；半条记录被截断（手工写 12 字节）且标志位为 True；负数/非整数抛错；
关闭后操作抛清晰错误；`sync()` 可调用。

**Commit:** `feat(storage): 墓碑日志（追加式删除标记，崩溃可恢复）`

---

## Task 2: 存储引擎接入

**Files:** Modify `src/sentidb/storage/engine.py`（+ `__init__.py` 导出）；Test 追加 `tests/test_storage_engine.py`

**要求：**
- `delete_document(doc_id) -> bool`：越界（`<0` 或 `>= count(include_deleted=True)`）→ `ValueError`；
  已删除 → `False`；否则写墓碑返回 `True`。
- `is_deleted(doc_id) -> bool`；`count(*, include_deleted: bool = True) -> int`（默认保持既有语义）；
  `iter_documents(*, include_deleted: bool = True)`。
- `stats()` 增加 `n_deleted` / `n_live`；`repair_report` 增加 `repaired_tombstones` / `ignored_tombstones`。
- 打开时：截断半条墓碑记录；`doc_id >= n_docs` 的墓碑**忽略并计数**（`logging.warning`，不中断）。
- 目录新增 `tombstones.log`；`close()`/`sync()` 覆盖它。

**测试：** 删除后 `is_deleted`/`count(include_deleted=False)`/`iter_documents` 行为正确；
重复删除返回 False；越界抛错；重开后墓碑仍在；半条墓碑被修复（构造真实字节）；
越界墓碑被忽略并出现在 `repair_report`；`stats()` 字段齐备；删除不影响向量段与文档文件字节数。

**Commit:** `feat(storage): 存储引擎支持墓碑删除（含越界墓碑防御与修复报告）`

---

## Task 3: 门面层 delete/update 与派生结构重建

**Files:** Modify `src/sentidb/db.py`；Test 追加 `tests/test_db.py`

**要求：**
- `delete(doc_id) -> bool`：写墓碑 → 检索索引标脏、事件树标脏、`event_of` 视图标脏。
- `update(doc_id, *, text=None, source=None, timestamp=None, metadata=None) -> int`：
  未提供的字段沿用旧值（`metadata` 为整体替换、`None` 表示沿用）；追加新文档（新 doc_id）→ 旧 doc_id 置墓碑
  → 返回新 doc_id；对已删除的 doc_id 调用 → `ValueError`。
- `rebuild_events()` **只重放存活文档**（跳过墓碑），并同步重建 `doc→canonical event` 视图。
- `events()/timeline()/event_documents()/event_detail()` 在树脏时**自动重建**（复用既有 `rebuild_events` 路径）。
- `stats()`：`n_docs` 表示**存活**数，另给 `n_deleted`。
- 写操作（add/import/delete/update）后索引与视图失效逻辑统一（别只失效一半）。

**测试：** 删除后 `search_similar` 不再返回该文档；删除后 `events()` 触发的重建使事件规模/跨度收缩
（与删除前对比，且断言"重建跳过墓碑"）；`event_documents` 不含已删文档；
`update` 返回新 id、旧 id 从检索中消失、新文本可检索到；连续两次 `rebuild_events()` 结果一致（确定性）；
对已删 doc 调 `update` 抛错。

**Commit:** `feat(db): delete/update（不可变更新）+ 派生结构重建跳过墓碑`

---

## Task 4: 查询/CLI/Web 一致性

**Files:** Modify `src/sentidb/query.py`、`src/sentidb/cli.py`、`src/sentidb/web.py`；Test 追加对应测试

**要求：**
- `query` 的 **pre 与 post 两种过滤模式都必须排除墓碑**（post 在结果后过滤，pre 在掩码构建时排除），
  且两者在充分过量候选时结果仍逐位一致（追加一条"含已删文档"的一致性测试）。
- 索引（brute 与 IVF）只用存活向量构建（Task 3 已保证重建，这里补一条断言）。
- CLI 新增：
  ```
  delete --data-dir DIR --doc-id N
  update --data-dir DIR --doc-id N [--text "..."] [--source ...] [--timestamp ISO] [--embedding ...]
  ```
  输出说明删除/更新结果（更新要打印新旧 doc_id）；`delete` 不存在/已删的 id → 退出码 1 带中文提示。
- Web：`/api/stats` 增加 `n_deleted`；所有读接口排除墓碑（复用门面层，无需额外过滤）；
  **不提供** Web 上的写操作（演示库只读，避免误删）。

**测试：** CLI 两个新子命令跑通并改变后续查询结果；退出码规则；`/api/stats` 含 `n_deleted`；
Web 检索在删除后不再返回该文档。

**Commit:** `feat(cli): delete/update 子命令 + 查询/Web 一致排除墓碑`

---

## Task 5: 真实库演练与文档同步

**Files:** Create `scripts/verify_p7_delete.py`、`reports/p7_delete_verification.md`；Modify `README.md`

**步骤：**
1. 复制 `data/p4_verify/db` 到 `data/p7_verify/db`（不动原库），打开并记录基线（n_docs、n_events、若干查询的 top-5）。
2. 删除 3 条真实文档（含一条是某查询的 top-1），记录：`stats()` 变化、该查询的 top-5 变化、
   受影响事件的规模/跨度变化（重建前后）。
3. 对一条文档做 `update`（改写文本），验证新 doc_id 可检索、旧 doc_id 消失。
4. **崩溃演练**：手工给 `tombstones.log` 追加半条记录 + 一条越界墓碑 → 重开 → 报告
   `repaired_tombstones` / `ignored_tombstones`，且存活数据不丢。
5. 把上述数字写进 `reports/p7_delete_verification.md`（含命令与结论）。

README 增加 `delete/update` 用法与"删除是墓碑 + 派生重建"的一句话说明；spec §13.6 的
"P4 不删除"指向 §14。

**Commit:** `test(p7): 真实库删除/更新演练与报告 + README/spec 同步`

---

## 完成定义（P7）

1. 墓碑日志、存储引擎、门面、查询/CLI/Web 四层的删除语义一致，且有测试覆盖崩溃与越界防御。
2. 删除后派生结构（检索索引、事件树、doc→event 视图）正确重建并跳过墓碑（有前后对比断言）。
3. 真实库演练报告存在且数字可复现。
4. 全量测试通过（预计 ≥ 460 项），无回归。
