# SentiDB P6 实现计划：混合查询 + 事件下钻 + Web UI + 课程报告

> 逐批执行：实现者子代理实现 + 测试，独立审查复核。

**Goal:** 补齐"可用性"这一层：把向量检索与结构化谓词组合成**混合查询**，提供事件时间线与下钻查询，
再给一个零依赖的 Web 演示界面，并把整套工作整理成课程报告草稿。

**Architecture:** 查询层放在 `src/sentidb/query.py`（策略可切换：后过滤 / 预过滤），
`SentiDB` 暴露 `query/timeline/event_documents`；Web 层 `src/sentidb/web.py` 用标准库 `http.server`
（不引入新依赖，任何机器都能起）；报告 `reports/course_report.md`。

---

## Task 1: 混合查询与事件下钻（`src/sentidb/query.py` + `db.py` 扩展）

**接口（精确）：**

```python
@dataclass
class QueryFilters:
    sources: tuple[str, ...] | None = None          # 平台白名单
    time_range: tuple[float, float] | None = None   # [lo, hi) epoch 秒
    event_ids: tuple[int, ...] | None = None        # 只保留这些事件（会自动解析别名）
    min_score: float | None = None                  # 相似度下界

class SentiDB:
    def query(self, text: str | None = None, *, vector=None, k: int = 10,
              filters: QueryFilters | None = None, backend: str = "brute",
              filter_mode: str = "post", oversample: int = 4,
              nlist: int = 256, nprobe: int = 8) -> dict
    def timeline(self, *, limit: int = 50, min_size: int = 1, status=None,
                 since: float | None = None, until: float | None = None) -> list[dict]
    def event_documents(self, event_id: int, *, limit: int = 20) -> list[dict]
    def event_count(self) -> int
```

**语义要求：**
- `query` 返回 `{"results": [...], "candidates": n, "filtered_out": n, "backend": ..., "filter_mode": ...}`；
  结果结构与 `search_similar` 一致（doc_id/text/source/timestamp/score/metadata）。
- **`filter_mode="post"`**：先取 `k*oversample` 个候选再过滤，不足 `k` 时自动提高 oversample 重试（最多 4 轮），
  仍不足就返回实际条数并在结果里给出 `"exhausted": True`。
- **`filter_mode="pre"`**：对暴力后端，先在掩码上筛出候选 doc_id 再打分（等价于"谓词先于向量"）；
  对 IVF 后端，谓词在候选桶内生效（文档里写明：IVF 的预过滤只能作用于已扫描的桶）。
- 两种模式在**充分过量候选**时应返回相同的 top-k（有测试钉住：`oversample` 足够大时 post 与 pre 结果一致）。
- `event_ids` 过滤要经 `canonical_event` 解析别名（台账与查询层一致）。
- `timeline`：按 `first_seen` 升序返回事件摘要（id/status/size/first_seen/last_seen/exemplar_texts），
  支持 `min_size`/`status`/时间窗过滤；`event_documents` 返回该事件（含别名）所属文档，按时间升序。
- `event_documents` 需要"文档 → 事件"的反向视图：`rebuild_events()` 时顺带记录 `doc_id → canonical event_id`
  （与 `OpinionPipeline` 的 `event_of` 同义），供下钻查询使用；重建后该视图必须与引擎一致（有测试）。

**测试（追加 `tests/test_query.py`）：** post/pre 一致性（oversample 充分时）；`min_score`/`sources`/`time_range`
各自过滤正确；`event_ids` 走别名；候选不足时的 `exhausted` 行为；`timeline` 过滤与排序；
`event_documents` 与该事件规模一致且时间有序；空库/无命中返回空结构而不报错。

**Commit:** `feat(query): 混合查询（谓词 × 向量）与事件下钻`

---

## Task 2: CLI 查询子命令（`src/sentidb/cli.py`）

新增：
```
query    --data-dir DIR --query "文本" [-k N] [--source weibo,zhihu] [--since ISO] [--until ISO]
         [--event-id N] [--min-score S] [--backend brute|ivf] [--filter-mode post|pre] [--nprobe N]
timeline --data-dir DIR [--limit N] [--min-size N] [--status active] [--since ISO] [--until ISO]
docs     --data-dir DIR --event-id N [--limit N]
```
要求：输出人类可读表格；`query` 显示 backend/filter_mode/候选数/被过滤数；退出码 0/1 规则同既有命令。

**测试（追加 `tests/test_cli.py`）：** 三个子命令在临时库上跑通；过滤参数生效；非法参数退出码 1。

**Commit:** `feat(cli): query/timeline/docs 子命令`

---

## Task 3: 零依赖 Web 演示（`src/sentidb/web.py` + `tests/test_web.py`）

**要求：**
- 标准库 `http.server` + `ThreadingHTTPServer`，不新增依赖。
- 启动：`python -m sentidb.web --data-dir DIR --embedding bge --port 8000`（`--host` 默认 127.0.0.1）。
- 路由：
  - `GET /` → 单页 HTML（内联 CSS/JS，无外部 CDN）：搜索框 + 平台/时间/最小相似度过滤 + 结果列表；
    下半部分是事件时间线（可点击展开某事件的文档）。
  - `GET /api/search?q=...&k=...&source=...&since=...&until=...&min_score=...&backend=...&nprobe=...`
  - `GET /api/timeline?limit=...&min_size=...&status=...`
  - `GET /api/event?id=N&limit=...` → 事件详情（摘要 + 文档列表）
  - `GET /api/stats` → 库统计（n_docs/dim/embedding/事件数/索引后端/缓存命中率）
- 启动时：打开库 → `rebuild_events()`（重放向量，不需要模型）→ 打印 URL 与统计；`--embedding` 仅在需要编码查询时使用
  （无 embedding 时搜索接口返回明确错误提示，时间线/统计仍可用）。
- JSON 一律 `ensure_ascii=False`；错误以 `{"error": "..."}` + 4xx 返回。

**测试（`tests/test_web.py`）：** 在后台线程启动服务（端口 0 自动分配），用 `urllib` 请求
`/`、`/api/stats`、`/api/timeline`、`/api/event`、`/api/search`（hash embedding），断言状态码与关键字段；
未知路由 404；参数非法 400。测试结束必须关闭服务（`server.shutdown()`）。

**Commit:** `feat(web): 零依赖 Web 演示（检索 + 事件时间线 + 下钻）`

---

## Task 4: 课程报告草稿与文档同步

**Files:** Create `reports/course_report.md`；Modify `README.md`

**报告结构（面向数据库课程评分）：**
1. 选题与动机：为什么不是图书管理系统；舆情事件提取与数据库内核的结合点
2. 系统架构：六层结构图 + 每层职责（存储/索引/查询/事件/演示/接入）
3. 核心设计与实现：CF-Tree（插入/吸收/分裂/平衡、RMS 稀释与硬半径）、事件生命周期（含回燃）、
   存储层（段文件/主索引/缓冲池/崩溃修复）、重建式恢复策略、IVF-Flat
4. 实验一：真实数据事件提取效果（1460 条，purity/AMI/ARI，阈值与参数扫描，两项优化）
5. 实验二：索引对比（1 万~50 万，recall/延迟/构建/内存，两种分布，IVF 工作点与维度灾难）
6. 工程决策与踩坑记录（含负结果：RMS 塌缩、合并距离误用、缓存键命名空间、fsync 边界）
7. 局限与后续工作（P4 未做 delete/update、贪心下钻非精确、代表文本近似、随机高维下 IVF 不可用）
8. 复现指南（命令清单）与测试规模（测试数量、真实数据验证脚本）

要求：所有数字必须来自仓库内已有报告/脚本输出，**不得编造**；引用文件路径与提交号。
README 增加 P4–P6 的入口（CLI 与 Web 用法）。

**Commit:** `docs: 课程报告草稿 + README 同步（CLI/Web/实验）`

---

## 完成定义（P6）

1. 混合查询两种过滤模式可用且一致性有测试；事件时间线/下钻可用。
2. CLI 三条新子命令可用；Web 演示可启动并有 HTTP 层测试。
3. `reports/course_report.md` 完整（8 节）且数字可追溯。
4. 全量测试通过（预计 ≥ 340 项）。
