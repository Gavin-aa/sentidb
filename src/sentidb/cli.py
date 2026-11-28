"""SentiDB 命令行：`python -m sentidb.cli <子命令>`。

四十四子命令按"要不要模型"分成两档，这不是实现细节而是**接口契约**，
所以直接写在 `--help` 里：

* 需要 Embedding：`mm-query` / `mm-hybrid`（查询文本要编码成向量）、`mm-import`
  （把语料编码成向量才能落盘），以及 `mm-vector --similar`（**纯向量 top-k**：按文本
  算查询向量；它的 `--vector` 那条路不需要模型，所以参数表里 `--embedding` 是可选的
  ——见子项目 0.5 的 spec §3.1）。`mm-export` 也有 `--embedding`，但只服务
  `--from-query` 那条路（整表 / 名单不要模型）。
* 不需要 Embedding：`mm-history`（某个实体的
  **版本序列**：只读 `versions.log` / `versions-by-key.tsv` 与 `commits.log` 的入库时间，
  一个向量都不读）、`mm-account`（账号管理：`--init` 引导第一个 admin，`--add` / `--list` /
  `--remove` 仅 admin；只写**旁路库** `app.db`，语料库的门面与模型一个都不碰）、
  `mm-workspace`（工作区的 7 个模式：`--list` / `--create` / `--select` / `--rename` /
  `--delete` / `--share` / `--unshare`；区与当前区都在**旁路库** `app.db`，一个向量都不读）、
  `mm-ws-add` / `mm-ws-remove`（工作区的**成员集**：加/移一个实体；`--workspace` 是覆盖、
  不改 `current_workspace` 表；`mm-ws-add` 主库有 ⇒ 只写 `member` 一行、**语料零字节变动**；
  主库无 ⇒ **转申请**：扣一次命令配额 + 写 `request(pending)`，不写成员行（D-46）；仅
  owner，`follow` 是边 ⇒ 3）、
  `mm-request`（申请队列：`--mine` / `--cancel` 给申请人，`--list` / `--approve` /
  `--reject` 仅 admin；审批的入库**行与向量同一个提交点**（`corpus.ingest_raw` →
  `store.put`），模型按库记录的那个建；抓取只在 `corpus._fetch_raw` 这一处，
  用例注入的是传输层 `corpus._http_get` 的 fake）、
  `mm-info`（**多模型库**的库信息：库路径 / `store_id` / `head` / `next_seq` / 每个 kind 的活行数 /
  索引数；只读提交点与行段，一个向量都不读）、
  `mm-status`（**状态预检**：一批 key 的在库 / 墓碑 / 在不在给定区 / 还在哪些区 / 版本数；
  只读，一个向量都不读。**"库里没有"不是错误**（rc=0）——它是预检，预检报错就等于按钮
  无法先说话）、
  `mm-version`（某一刻**可见的那一版**的列值 + 与上一版的差异；只读，缺省时刻 = `head`。
  它把引擎的 `read_at(seq)` 接出 CLI——"赞 98 → 赞 120"这类"看变化"以前没有出口）、
  `mm-audit`（**读**审计表：谁在什么时候对哪个实体做了什么。倒序 `id DESC`、默认
  `--limit 50`（`0` = 只数不列）、三个过滤 `--who` / `--cmd` 前缀 / `--kind`；仅 admin。
  它是 `audit` 的**唯一读口**——在那之前这张表只写不读。**只读**：读命令不写审计）、
  `mm-snapshot`（**整库冷备**：把当前已提交状态拷成一个独立、可直接打开的库目录。
  库是单进程独占锁 ⇒ 连"停机 `cp -r`"都不安全，而它是今天**唯一**的安全备份手段；
  只拷盘上已提交的字节，一个向量都不读、不写审计）、
  `mm-stats`（**结构读数一次打全**：`mm-info` 那 8 行的超集——边 / 节点 / 向量行与死行 /
  版本索引 / 孤儿尾巴 / 时态差异 / 每列一张直方图 / `--commits` 的入库时间。只读：
  结构读数拿锁、统计采集走 `recover="report"` 的只读句柄，一个向量都不读）、
  `mm-config`（**读写旁路库 `app.db` 的 5 个阈值**：`--list` 只读、`--set KEY VALUE`
  改一个（写成功记一行审计，与阈值同一次提交）；两个模式**仅 admin**。阈值每次从
  `config` 读、不缓存 ⇒ 改完下一次命令立刻生效。一个向量都不读）、
  `mm-quota`（**读配额账**：`quota` 的两本账——命令次数（会拒绝：日 / 月阈值从 `config` 读）
  与 raw 字节（只记不拒）。默认看**自己的**（任何登录者都能用——"我今天还剩几次"正是普通
  用户最需要的数字）；admin 的 `--all` / `--principal` 才看别人。末尾汇总的阈值与拒绝点同源）、
  `mm-relational`（**不带向量条件**的关系读写面：按主码查一条 / 列出实体 / 按作者 / 按赞数 /
  按区。`mm-query` 的三个条件全部必填，而"列出一个人的所有回答""按主码看一条实体"今天
  没有命令能做；**不支持**的过滤会**报错**而不是静默忽略。一个向量都不读）、
  `mm-graph`（**多跳**图查询：`--seed` + `--hops` 的 BFS **最短距离分层**，或
  `--path A B` + `--max-depth` 的最短路。分层口径是"最短距离恰好 k"——一个节点只属于
  一层（`graph/traverse.py` 的 G110 教训；"恰好 k 步可达"会让同一节点出现在多层里）。
  只读边段，一个向量都不读）、
  `mm-graph-stats`（**图上的读数**：`--mode degree` 给每个用户键的 `out/in/total_degree`、
  `--mode components` 给连通分量（无向；**没有边时每个节点各自一组**）、`--mode community`
  给社群划分（标签传播，**初始标签取键的哈希**、按排序迭代 ⇒ 同一份数据两次跑逐行相同，
  没有 `random`）。走 D-01 的 `Result` ⇒ 行身份是 `(kind, src_id)`、其余是**合成列**，
  所以 `--into` 落成的制品能被 `mm-graph --among` / `mm-agg --from` 接着吃。只读：
  不写审计、不提交、不建段，一个向量都不读）、
  mm-event-sign / mm-event-list / mm-event（**事件实体化**，M5 / D-05）：
  mm-event-sign 把一批候选成员**冻结**成一个事件（E-001，每库自增；候选摘要给机器、
  事件号给人），也能 --add / --remove 出**新版**（v2，v1 永不改写）与 --withdraw
  （标记撤回、不删制品）；mm-event-list 列出签字过的事件**外加还没签过字的候选**
  （"巡"的另一半）；mm-event --event E-001 按号取成员并标出"库里已删"的墓碑成员。
  `mm-batch` / `mm-crawl`（**批次与扩库**，M6 / T-22、T-24）：`mm-crawl --start` 把一批
  键交给爬虫，在**独立进程**里逐条抓取，进度写 `app.db` 的批次行（页面关了、换个终端
  `--status` 还看得见）；`--stop` 先协作（`stop_requested`）后硬杀（PID + `taskkill`）；
  `--retry` 是**新批次引用旧批**（`only_failed`）。`mm-batch --list` / `--show B` 读批次
  与**逐条结果**（失败原因落在 `batch_item.reason`）。状态五个：`running` / `done` /
  **`partial`** / `failed` / `interrupted`（后两个不是一回事：一个是"数据不行"，一个是
  "我们叫停/进程没了"）。三条写动作要 admin、各写一行审计（**一条批次一行**，不是每条
  一行）；扩库**不消耗用户命令配额**，但字节账照记；四条都一个向量都不读）、
  `mm-restore`（**从快照恢复**，M6 / T-25）：拷快照文件 + 删掉 `SNAPSHOT.json`
  （它在 ⇒ 目标是只读快照）+ **重建派生索引**（快照不带索引；报条目数与耗时）。
  **`store_id` 会变** ⇒ 恢复出来的是「同一份数据、另一个库身份」；`--force` 只覆盖
  快照自己的文件，目标里的陌生文件一个都不删；要 admin、写一行审计）、
  `mm-ui`（**本机研究台**；读面 + **一条**受控写动作「导出」）：起一个 `http.server`，页面上的每个数字都来自一次
  `mm-* --json`（`sentidb/ui/views.py` 只调 `mm-info` / `mm-profile` / `mm-stats` /
  `mm-relational` 四条）。前端**不实现任何查询**，所以"每个数字来自真命令"是结构性保证；
  做不了的按钮 `disabled` 且 `title` 写明缺口编号。`mm-ui` 不需要登录（只起服务），
  游客态由页面自己探出来再把入口灰掉）。
  **只认签字过的事件**：候选摘要 ⇒ 3 并指向 --from。签字/修订/撤回写一行审计，
  两条读命令不写；一个向量都不读）、
  `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`（**语料**：仅 admin。
  前两条走 `corpus._fetch_raw` 抓取入库（行 + 向量同一提交点），抓到之后把 raw 字节
  记到执行者名下（`quota` 的 bytes 账，只入账、不拒绝）；`--delete` 不可逆：`user`
  走既有级联 K1–K6（`cascade.delete_user`），其余 kind 走引擎的 `delete_many`，
  非交互形态必须给 `--yes`）、
  `mm-login` / `mm-logout`（登录 / 登出：只读写
  `<app-db 目录>/.sentidb/<principal_id>.session` 这一个**凭据文件**，每 principal
  一个、互不顶替；`mm-login` 要算 `store_id` 所以带 `--store`，`mm-logout` 不带），
* `query`（P6）**需要模型**：查询文本要编码成向量，所以 `--embedding` 得在场（默认 hash，
  库是 bge 建的就必须显式给）。**给了 `--where` 也照样需要**——谓词只决定"在哪些文档里
  搜"，不会让查询文本变成不需要编码的东西；真正不需要模型的是 API 上的
  `query(vector=...)`（直接给向量）以及 `analyze` / `explain` 这两条只读命令。
  这里曾被写成"只给过滤条件就完全不需要模型"，是错的（F20（六）实测：不带 embedding 打开库
  再 `db.query("地震")` 会抛 `RuntimeError`），README 已按实测改正，此处对齐。
* `hybrid`（线 4）**需要模型**：查询文本要编码成向量。它把上面那条关系查询筛出的
  `content_id` 集合当作候选，**只在这个集合里**做向量检索——"我关注的人写的、赞同 > 100
  的回答里，和这句话最像的 10 条"。**两个库是两个库**：关系侧 `--db`、向量侧 `--data-dir`，
  两者之间 `content_id ↔ doc_id` 的桥必须由 `--content-ids` 显式给出（给建库时那份
  JSONL 即可：行号就是 doc_id；也可以给 `.json` 的列表/对象）。顺序（关系先 / 向量先）
  默认按 `hybrid_query` 算出来的两个代价选，`--explain` 把顺序与**理由**打出来。
  这条查询**旧模型表达不出来**：`query` 的谓词只认文档字段，而"我关注的人"要 `follows`
  表——没有它就没有这个维度。
* `mm-query`（线 5）**需要模型**：**多模型查询语言**——一条语句同时说图、关系、
  向量（`FIND … FOLLOWING … WHERE … SIMILAR … TOP … PLAN …`，`EXPLAIN` 写在最前面
  就只出计划）✓。它与下面那条 `mm-hybrid` **共用同一套执行管道**（同一份开库、
  同一份计划打印 ✓），差别只在"条件从哪来"：这边是**一条解析出来的语句** ✓、
  那边是几个旗标 ✓。`WHERE` 今天只支持 `voteup_count > <非负整数>` ✓ ——
  因为执行器真的只下推这一个下限 ✓；写别的**当场报错并说清理由** ✓，
  而不是被"理解"成一个近似条件 ✗。`FOLLOWING` 收**人能读的 `url_token`** ✓，
  引擎要的 `user_id` 由查询语言这一层解析 ✓。
* `mm-hybrid`（线 5）**需要模型**：它是 `MultiModelStore` 的**第一个生产调用方**
  （线 5 到 Task 14 为止 showcase 只有测试调用方，那正是 spec §1.2 给这个项目定的病）。
  与线 4 的 `hybrid` 的差别**只有库的个数**：这里只有 `--store` 一个多模型库——三个投影
  同属一个库、同一个提交点，所以**没有 `--content-ids` 那座桥要有人维护**（spec §4.5）；
  关系条件也只是两个**值**（`--follower` / `--min-voteup`），不是 SQL 片段与表名。
  `--explain` 报出两种代价、候选数 m、翻转点 m* 与选路理由，**并且它照样要
  `--embedding`**——多模型的计划会先把查询向量校验一遍（"一份跑不起来的查询不该拿到
  一份计划"），这一点与线 4 的 `hybrid --explain` 不同；`--verify` 先跑一遍 I-MODEL
  校验。旧路 `hybrid` 按 §4.5 不再接新查询，但**一行代码都没删**（它的用例钉着 SQL
  那一半的读数，见计划 G119 现象二）。
  **模型的维度按库记录的那个定**（Task 18）：`--embedding hash` 的维度是"选择"，
  所以按库的 `vector_dim` 建（库是权威，spec §1.2）；`--embedding bge` 的维度是
  "模型的事实"，与库不符时报错并**说清两个数**。`cli.HASH_DIM` 那个默认值只留给
  "库里还没有向量、没有第二个写入方"的情形。

P7 的两条写子命令（`delete` / `update`）都**不改动段文件与 doc_id**（spec §14）：删除是
追加一条 8 字节墓碑，更新是"追一条新版本 + 墓碑旧版本"（copy-on-write）。于是"要不要模型"
在 `update` 上分成了两半：改文本要重新编码（必须给 `--embedding`），只改来源/时间/metadata
则直接复用旧版本那一行的向量——**模型都不必加载**。删除后的可见性在查询层立即生效，
事件层要等重建，所以这两条子命令的输出都会说明"树会在下次读到事件时重建"。

**`mm-` 前缀 = 库域 + 命令层鉴权**（spec §1.1 / §6.1）：带 `mm-` 的命令**一律要求登录**
（`mm-query` / `mm-hybrid` / `mm-history` 也算），身份从 `--app-db` 目录下的
`.sentidb/<principal_id>.session` 解析，库一律经 `_open_mm_store` / `_open_app_db`
两个入口打开。两条**结构性豁免**：`mm-account --init`（引导，仅空表时可用）以及
`mm-login` / `mm-logout`（身份机制本身——登录不能要求先登录，登出的"过期 / 身份不确定"
两条出口恰恰要在没有有效身份时可用）。

退出码是**六档**（码表见 `EXIT_OK/EXIT_ERROR/EXIT_BUSY/EXIT_USAGE/EXIT_CORRUPT/
EXIT_UNSUPPORTED`，出处 spec-3 §13）：0 = 干成了；1 = 参数/数据错误（**库的路径不存在**
——doc 库的 `--data-dir` 与 `mm-*` 的 `--store` 同一档；维度不符、模型对不上……，**兜底**
那一档）；2 = **库被别的进程占着**（可重试）；3 = **命令行用法错误**（重试无用）；4 =
**库损坏**（`Corrupt`，字节坏了）；5 = **格式不认识**（`UnsupportedFormat`，旧库/旧索引/
盘不提供可靠锁）。⚠️ 两条**前置状态**分得开（D-52）：`--store` 不存在 + **已登录** ⇒ 1
（"这个路径现在不存在"是数据状态），+ **未登录** ⇒ 3（门在前面，他该先登录）。错误一律是
一句中文到 stderr，**绝不吐 traceback**。argparse 自己的用法错误记 3，提示由 argparse
打，比我们自己拼一遍更准——**不许**把它原样当 2 放出去：2 在码表里是"忙，等会儿重试"。

**读注释的约定**：本文件里出现的**「将来」一律是论证用的反例，不是对可达性的断言**；
某条分支/某段代码**现在**有没有人走到，以注释里**点名的具体 handler** 为准。
（T-a 那句「本分支今日不可达」就是因为没有这条约定才被当成事实写下的，而它在 T-c
落地 `mm-login` / `mm-logout` 之后已经过期。）

约定：
* `--embedding` 默认 `hash`（`HashingEmbedding`，确定性、离线），`bge` 才需要模型权重；
* 打开已有库时 `--embedding` 传了就必须与盘上一致：拿 512 维的 hash 去查 bge 建的库，
  余弦名次全是噪声，这种错必须在**开库时**报出来（`info --embedding bge` 也能验这一点）；
* `search`/`query --backend brute|ivf`（P5/P6）选检索后端：`brute` 是全量精确基线、
  `ivf` 是自研 IVF-Flat 近似索引。**输出必须写明这次是谁在回答**：近似索引给的名次与暴力
  不同是正常的（那是 recall 的代价），但不标注就成了"结果不可信"而不是"结果可解释"。
* `query` 的执行方式**由系统选**（线 2）：`--backend` / `--filter-mode` / `--nlist` /
  `--nprobe` 的默认值都是"交给代价模型"（`auto` / 不填），输出里会打印选中的计划与理由；
  显式给值等于把计划空间钉在那一条上（调试开关，旧脚本显式传 `post` 得到的仍是 `post`）。
  让用户告诉系统"该怎么执行"是脚本的特征（设计文档 §1 诊断第 2 条），这一条改的就是它。
  `--recall-target` 是这条路上的调节旋钮：估计召回的下限，规划器只在达标的计划里挑最快的。
* `query` 的过滤条件**只有谓词语言一个入口**（`--where`，见 `sentidb.predicate`）：
  平台、时间窗、doc_id 都写成表达式，`_check_args` 在开库前解析一遍。此前它们是
  `--source/--since/--until` 三个结构化参数，与 `timeline` 的**同名参数语义不同**
  （`query` 问"单条文档落在哪"，`timeline` 问"事件跨度与窗口是否重叠"）——
  同一个名字指两件事，README 只能靠一句警告来兜。Task 12 把 `query` 那三个删掉了，
  "同名不同义"随之消失。**`--event-id` 与 `--min-score` 刻意留着**：它们不是文档字段
  （事件归属要经台账解析别名，分数要打完分才有），谓词语言里不收录，理由见
  `predicate.py` 的模块文档。它们与 `--where` **可以同时给**，一起给时是合取——
  正因为不是文档字段，谓词语言收不了它们，而设计文档给的典型问法（"微博上、这三天内、
  属于**这个事件**的、和这句话最像的 10 条"）恰恰要求文档谓词与事件过滤一起生效。
* `timeline` 的时间窗已改名为 `--overlap-since/--overlap-until`：名字本身说明它是
  **事件跨度重叠**语义（事件只要有一段时间落在窗口里就命中）。`--since/--until` 保留为
  **同一个参数的别名**（旧脚本与报告不破），帮助文本与 README 一律用新名。别把它与谓词
  里的时间比较当同一个东西：谓词里写什么就是什么，"到 14 号"要写成
  `timestamp < '2023-11-15'`。

* **迁移那七条**（住在 `sentidb/mmcmd/`，一条命令一个模块，2026-11-07）：`mm-import`（批量建库：
  `--from-raw` 知乎录制 / `--from-jsonl` 自定义 schema；模型**必须在建库那一刻**定，因为
  `schema.json` 只有那一次合法写入时机）、`mm-verify`（体检：结构 + 逐实体缺口，`ok` 与
  `fully_verified` **分开说**）、`mm-rebuild`（重建派生索引：`--dry-run` 先给"能省多少"）、
  `mm-compact`（账 + 回收派生结构；v1 明写「目录不会变小」）、`mm-events` / `mm-timeline`
  （事件层与时间线：纯派生、**不落库**）、`mm-explain`（解释**真实的**暴力扫计划，
  不打印写死的表）。除 `mm-import` 外都没有 `--embedding`。

* **研究工作面那四条**（也住在 `sentidb/mmcmd/`，2026-11-08）：`mm-export`（把一次取数
  交付成**三件能互相印证的产物**：数据文件 + `codebook.csv` + `manifest.json`；
  `--from-query` 那条路要模型，整表 / 名单**不要**）、`mm-agg`（按维度分组算度量：
  `--by` / `--measure`，每个数都带"分母是什么、缺失多少、零值算不算"）、
  `mm-profile`（**数据画像**：这个库能回答什么、不能回答什么——缺席第一次有了名字）、
  `mm-repro`（给一份产出物写档案、`--check` 拿回来核对）。四条里只有 `mm-export`
  的参数表有 `--embedding`（且只服务 `--from-query`）。

* **M1 制品层**（2026-11-14，D-01）：`Result` 落在 `<store>/.results/<NAME>.jsonl` +
  `<NAME>.jsonl.manifest.json`（后者就是 `sentidb.study/1`，`mm-repro --check` 认它）。
  命令面由两条腿接上——写：`mm-relational --into`；读：`mm-relational --from`（把制品
  换成**行源**）/ `--among`（**键集约束**，行仍来自库里）。另加 `mm-rekey`（**换身份**：
  把一片内容的键集投影成一片用户的键集，只做正向；悬空默认报错、`--drop-missing` 才丢）。
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import random
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sentidb.embedding.base import EmbeddingModel

# `--where` 的解析只此一处：与查询层用的是**同一个** `predicate.parse`，
# 所以"CLI 放行、查询层报错"这种分叉不可能发生。
from sentidb.predicate import parse as parse_predicate

# `--where` 的**另一半**：按 AST 判"这条谓词引用了哪张表"的那段逻辑要节点类型。
# 词法与语法仍然只有 `predicate.py` 一处定义——这几个名字只是它的公开面，不是第二份语法。
from sentidb.predicate import And, Between, Compare, Contains, InSet, Not, Or

# 线 5 的多模型库：`mm-hybrid` 用它的 `MultiModelStore` 与执行顺序清单。
# **import 的是模块，不是 `HYBRID_ORDERS` 这个名字**：写成限定名 `multimodel.HYBRID_ORDERS`
# 让这个名字只归它的模块，避免 CLI 顶层多出一份同名常量、两处各说一套。
from sentidb import multimodel

# 旁路库 `app.db`（角色 / 工作区 / 申请 / 配额 / 审计）：`mm-account --init` 用它引导
# 第一个 admin。**这八张表**的 DDL、路径规则与口令哈希只有 `appdb.py` 一份——本文件
# 一段 DDL 都不写（判据按"表名属于 app.db 那八张"扫 `src/`；`annotation` / 导入批次 /
# `dangling_exception` 三张仍归各自 spec、本轮不建，也不由本模块建）。
from sentidb import appdb

# 语料抓取/入库的接缝（`make_task_key` / `_fetch_raw` / `parse_raw` / `ingest_raw`）：
# 审批路径（流程 C）与 `mm-corpus-add` / `mm-corpus-update` 都只经这里取 task_key 与 raw，
# **不在本文件另写一份抓取分派**。真实网络在 `corpus._http_get`（唯一出口）；用例注入的是
# **传输层**的 fake（替换 `_fetch_raw` 只能证明调用点存在，替换传输层才能证明抓取代码跑通）。
from sentidb import corpus

# 级联删除（K1–K6，spec-2 §4）：`mm-corpus-delete` 的 `user` 那一格**只调用这一层**，
# 不在 CLI 里另写一套"删用户还要带走什么"的规则——那正是线 5 把规则与引擎分开的理由。
from sentidb import cascade

# 派生快照（`docs/18` §11.4）：`mm-profile` / `mm-stats` 的输出按「提交点 + 参数 +
# 代码」落在系统临时目录。它只做"命中就原样打印、未命中悄悄重算"，**不碰计算逻辑**；
# 与库对不上（或读不出来）一律当没有，绝不给旧数。
from sentidb import derived_cache

# 结构性损坏单独一档打「库损坏：…」（F1）：`Corrupt` 是 `ValueError` 的子类，
# 落进下面那条统一出口会打成「错误：CORRUPT：…」，与"参数写错了"混成一档。
# `Busy` / `UsageError` 也在这里取：退出码的两档特殊语义就挂在这两个类型上（见
# `main()` 的映射），而"哪个类型是哪一档"只许有这一份定义（`segment_kind` 一处）。
from sentidb.storage.segment_kind import Busy, Corrupt, UnsupportedFormat, UsageError
# 库被占用抛的是**内部类型** `DataDirBusy`，多模型库按 Z10 把它转抛成公开的 `Busy`。
# 退出码 2 的语义是"库被别人占着，**等会儿再试**"——它与"哪个库"无关，所以 CLI 把
# 两族一起收下（见 `main()` 里那两条 `except`）。
# **不许接宽到 `RuntimeError`**：那会把内部错误也说成"忙"，把真 bug 藏在一句"等会儿重试"后面。
from sentidb.storage.lockfile import DataDirBusy


# hash embedding 的固定维度：库的维度由它决定，"同一份数据用 hash 还是 bge"只是精度不同
HASH_DIM = 512
# info/events/rebuild 不想校验模型名时用的哨兵：SentiDB 把它当"调用方不关心"
UNSPECIFIED_EMBEDDING = "unknown"

# ---- 进程退出码的**码表**（全仓唯一一份）----
# 六档，逐档回答一个不同的问题，**不许合成一档**（出处是 spec-3 §13 的"已定"那一行：
# 0 成功 / 1 兜底 / 2 `BUSY` / 3 `USAGE` / 4 `CORRUPT` / 5 `UNSUPPORTED_FORMAT`；
# 六档的恢复登记在 DECISIONS **D-47**）：
# * `EXIT_OK`（0）：干成了；
# * `EXIT_ERROR`（1）：参数/数据错误——"重试无用，去改输入或修库"（**兜底**那一档）；
# * `EXIT_BUSY`（2）：**别人占着这个库，等会儿再试**。可重试是它与 1 的全部区别，
#   上层脚本靠这一位决定"要不要自动重跑"，所以它必须是单独一档；
# * `EXIT_USAGE`（3）：命令本身写错了（argparse 拒收、参数与子命令的契约不符、
#   没给子命令）——**重试无用**，要让用户去改命令；
# * `EXIT_CORRUPT`（4）：**库损坏**（`Corrupt`）——"这不是你命令写错了，也不是忙，
#   是盘上的字节坏了"。上层据这一档决定"报修/从快照恢复"而不是重跑；
# * `EXIT_UNSUPPORTED`（5）：**格式不认识**（`UnsupportedFormat`）——旧库/旧索引/
#   不提供可靠文件锁的盘；报错里带重建或处置指引，同样**重试无用**。
# 2 与 3 的区分是承重的：argparse 的用法错误原本原样返回 2，于是"命令打错了"被上层
# 误读成"忙，等会儿重试"，重试到天亮也不会成功（见 `_parse_args` 的归一）。
EXIT_OK, EXIT_ERROR, EXIT_BUSY, EXIT_USAGE, EXIT_CORRUPT, EXIT_UNSUPPORTED = 0, 1, 2, 3, 4, 5

_SNIPPET_CHARS = 40          # 表格里的文本片段长度（够看清主题，又不至于把表挤散）
_DAY = 86400.0

# `--app-db` 的说明**只此一份**：六条 `mm-*` 都挂着它（session 靠它定位），复制六份的结果
# 是有一天只改对五份——而 help 正是用户核对"这个参数锚在哪"的地方。
_APP_DB_HELP = ("旁路库路径（**缺省** = <仓库根>/data/app.db；显式给的相对路径按**当前目录**"
                "解析——只有那个缺省值锚在仓库根）")

# `--workspace` 的说明：**共同部分只有一份**（两条命令的语义逐字相同），而"名次预算那个旋钮
# 在哪"**必须按命令分开**——`mm-query` 没有 `-k`（它的旋钮是语句里的 `TOP n`），
# 把 `mm-hybrid` 的 `-k` 写进 `mm-query --help` 就是"一条命令的 help 描述另一条命令的参数"。
_WORKSPACE_HELP_COMMON = ("只看这个工作区（**只认 ws_id**；`main` = 主工作区 = 全库）。"
                          "给了它就是**覆盖**当前区、**不改** `current_workspace` 表；"
                          "不给则用 `--select` 存下的当前区（都没有 ⇒ 主工作区）。")
_MM_HYBRID_WORKSPACE_HELP = (
    _WORKSPACE_HELP_COMMON
    + "⚠️ `-k` 是过滤前的名次预算：区内成员可能不在全库 top-k 里")
_MM_QUERY_WORKSPACE_HELP = (
    _WORKSPACE_HELP_COMMON
    + "⚠️ 语句里的 `TOP n` 是过滤前的名次预算：区内成员可能不在全库 top-k 里")


def _embedding_class(kind: str) -> type:
    """按名字解析 Embedding 类（**惰性 import**）。

    `bge` 会去加载 sentence-transformers 与权重（数秒 + 数百 MB），而 `hash` 与
    "不需要模型"的那些子命令完全不该付这个代价——`--help` 也不该卡住。
    """
    if kind == "hash":
        from sentidb.embedding.hashing import HashingEmbedding

        return HashingEmbedding
    if kind == "bge":
        from sentidb.embedding.bge import BgeEmbedding

        return BgeEmbedding
    raise ValueError(f"未知的 embedding 类型：{kind!r}（可选 hash / bge）")


def build_embedding(kind: str) -> EmbeddingModel:
    """按名字建一个 Embedding（不缓存；CLI 内部走 `_embedding`）。"""
    return _embedding_class(kind)(dim=HASH_DIM) if kind == "hash" else _embedding_class(kind)()


_EMBEDDING_CACHE: dict[str, tuple[type, EmbeddingModel]] = {}


def _embedding(kind: str) -> EmbeddingModel:
    """进程内复用同一个 Embedding 实例：模型加载是秒级开销，一次 CLI 调用只该付一次。

    缓存键是 `(名字, 实现类)` 而不是只有名字：同一份数据在不同测试/不同进程里
    可能被换成桩实现（测试会 `monkeypatch` 掉 `BgeEmbedding`），只认名字就会把
    **上一个类**的实例递给调用方——那会让"库是用什么模型建的"这项校验静默失效，
    而它正是最不该出错的地方。
    """
    cls = _embedding_class(kind)
    cached = _EMBEDDING_CACHE.get(kind)
    if cached is None or cached[0] is not cls:
        cached = (cls, cls(dim=HASH_DIM) if kind == "hash" else cls())
        _EMBEDDING_CACHE[kind] = cached
    return cached[1]


# ---- 输出排版 ----
#
# 中文字符在等宽终端里占两列，按 `len()` 补空格会让表头错位，所以按显示宽度算。


def _dw(text: str) -> int:
    """字符串的终端显示宽度（CJK 宽字符算 2 列）。"""
    return sum(2 if _is_wide(ch) else 1 for ch in text)


def _is_wide(ch: str) -> bool:
    """CJK 宽度判定（East Asian Width = W/F）。

    这里**把 Ambiguous（A）里的常用标点一并算宽**（省略号 `…`、破折号 `—`、
    各种全角/弯引号）：它们在中日韩字体里就是占两列，而表格里的文本片段必然
    带省略号——少算一列，整行的列就会串位，表格也就失去了对齐的意义。
    """
    cp = ord(ch)
    return (
        0x1100 <= cp <= 0x115F
        or 0x2013 <= cp <= 0x2014
        or 0x2018 <= cp <= 0x201F
        or 0x2026 == cp
        or 0x2030 == cp
        or 0x2E80 <= cp <= 0xA4CF
        or 0xAC00 <= cp <= 0xD7A3
        or 0xF900 <= cp <= 0xFAFF
        or 0xFE30 <= cp <= 0xFE6F
        or 0xFF00 <= cp <= 0xFF60
        or 0xFFE0 <= cp <= 0xFFE6
    )


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _dw(text))


def _table(headers: list[str], rows: list[list[str]], *, gap: int = 2) -> list[str]:
    """按各列最大显示宽度对齐的文本表（最后一列不补空格，免得行尾带一堆空白）。"""
    cells = [[str(c) for c in row] for row in rows]
    widths = [_dw(h) for h in headers]
    for row in cells:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], _dw(cell))
    out = ["  ".join(_pad(h, w) for h, w in zip(headers, widths)).rstrip()]
    for row in cells:
        out.append((" " * gap).join(
            _pad(cell, w) for cell, w in zip(row, widths)).rstrip())
    return out


#: 展示层的**唯一时区**（spec-1 §6.3：全仓唯一时区 = `Asia/Shanghai`）。
#: 没有 tzdata 的环境退回固定 `+08:00`（Asia/Shanghai 今天不实行夏令时）：
#: 宁可给出一个明确的偏移，也不要把一个会被读成 UTC 的裸时间印出去。
#: ⚠️ 登记：固定 `+08:00` 退路**不处理 1991 年前的历史夏令时**（那种时间戳不在本库
#: 的数据范围里；真遇到要装 tzdata，而不是在这里补一张历史规则表）。
try:
    _SHANGHAI = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:                       # pragma: no cover - 视环境
    _SHANGHAI = timezone(timedelta(hours=8))


def _fmt_time(ts: float) -> str:
    """epoch 秒 → `2026-06-15T16:46:01+08:00`（**Asia/Shanghai**，spec-1 §6.3）。

    **全文件只有一个时间格式化口**：展示层的唯一时区就是 `Asia/Shanghai`，所以入库
    时间（`mm-history`）、`timestamp=`、时间直方图、检索命中、事件首末见这些口用的是
    同一个函数——不是"某一个命令用了另一个"。

    末尾那段 `+08:00` **不是装饰**：没有它，同一个串会被读成 UTC、整整差 8 小时，
    而且不会有任何判据红。所以这里走 `isoformat`（带偏移），**不用** `...Z`。
    """
    return datetime.fromtimestamp(float(ts), _SHANGHAI).isoformat(timespec="seconds")


def _fmt_minute(ts: float) -> str:
    """epoch 秒 → `2026-11-13 22:41`（**Asia/Shanghai**，只到分）。

    D-02 的显示口径：**版本号不对外**，一切要指认"哪一版"的地方都显示观测时间，而且
    "界面只显示到分"。所以它按分钟截断——`_fmt_time` 那份带秒与 `+08:00` 的是**入库
    时间**的读法（`mm-history` 那些表），两者服务两种口径，不互相顶替。
    """
    return datetime.fromtimestamp(float(ts), _SHANGHAI).strftime("%Y-%m-%d %H:%M")


def _snippet(text: str, limit: int = _SNIPPET_CHARS) -> str:
    """表格里的单行片段：换行会把一行拆成多行，直接抹平。"""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


# ---- 时间参数（ISO → epoch 秒）----


# ---- 子命令 ----

# ---- 事件参数（把"事件划分"这件事变成可指定、可持久化的）----
#
# 事件树不落盘、每次打开都按已存向量重放重建（spec 13.4），而**重建的结果完全由
# 这几个参数决定**。它们曾经既不在 CLI 上、也不在 meta.json 里：于是一个按
# threshold=1.1 建的库，被一次 `rebuild` 用默认的 0.5 重放成了另一棵完全不同的树
# （实测同一份 2000 条数据：14 个事件 vs 1030 个），而且两边都不报错。
# 现在：`import` 落盘、其余子命令可临时覆盖，`info` 如实回显"当前用的是哪一套"。

_EVENT_PARAMS = ("threshold", "absorb_radius", "merge_distance", "cooldown_seconds",
                 "burst_min_size", "merge_window_seconds", "merge_max_candidates",
                 "n_exemplars", "branching_factor", "max_leaf_entries")

# 这张表是 CLI 与 Web **共用**的：两个入口是同一个库的两个门，参数名/默认值/帮助
# 一旦分叉，"用 CLI 调好、再用 Web 看"就会得到两张不同的事件时间线。
EVENT_PARAM_FLAGS = (
    ("--threshold", dict(type=float,
                         help="CF-Tree 吸收阈值（RMS 直径）。默认 0.5；BGE 单位向量空间下"
                              "实测推荐 1.05~1.1（0.9 偏碎、≥1.2 会塌缩成 1 个事件）")),
    ("--absorb-radius", dict(type=float, default=None, dest="absorb_radius",
                             help="可选的硬半径：新点到簇质心的距离上界（不被簇规模稀释）。"
                                  "默认关闭；宽阈值（≥1.2）时开 1.0 可防塌缩")),
    ("--merge-distance", dict(type=float,
                              help="事件合并的质心距离阈值。默认 0.25（惰性但安全）；"
                                   "**必须远小于 threshold**，实测 0.4 起开始吞并不同事件")),
    ("--cooldown-seconds", dict(type=float,
                                help="事件冷却秒数：超过这么久没有新文档即归档（默认 86400）")),
    ("--burst-min-size", dict(type=int,
                              help="规模达到多少条才算「持续活跃」（默认 5；评测脚本用 20）")),
    ("--merge-window-seconds", dict(type=float, default=None, dest="merge_window_seconds",
                                    help="只合并这么近的事件（默认 = cooldown）")),
    ("--merge-max-candidates", dict(type=int, dest="merge_max_candidates",
                                    help="一轮 sweep 里参与合并的事件数上限（默认 500）。"
                                         "超过就整轮跳过合并（info 会报跳过了多少轮）")),
    ("--n-exemplars", dict(type=int,
                           help="每个事件保留多少条代表文本（默认 5）")),
    ("--branching-factor", dict(type=int,
                                help="CF-Tree 内部节点扇出（默认 8，须 ≥2）")),
    ("--max-leaf-entries", dict(type=int,
                                help="CF-Tree 叶节点容量（默认 16，须 ≥2）")),
)


# ---- 线 4：关系查询与混合查询（Task 10）----
#
# 这两条子命令是把线 4 前面九步（存取路径规划器 / 自研 B+ 树 / 连接执行 / 跨表事务 /
# 混合查询）接上用户的那一步：在那之前，"关系 + 向量"只存在于 API（`db.hybrid_query`），
# 命令行里看不见。与 `query` 的关系是**同一份谓词语言加一种字段子集**：
# `query --where` 只认文档字段（source / timestamp / doc_id），这里的 `--where` 还认
# `表.列`（`answers.voteup_count`）。语言本身没有再分叉（见 `predicate.py` 模块文档）。

#: 存取路径那几行里"两个代价"的格式：4 位有效数字，与 `planner._ms` 同一口径。
#: 不 import 那个私有函数：它是 planner 内部的行内小工具，跨模块引用私有名比抄一行
#: f-string 更容易在改名时静默分叉。**要改口径就两边一起改**，这一行是那处提醒。
def _parse_joins(specs: list[str]) -> list[tuple[str, str, str]]:
    """`--join` 的写法 `表:对端列:本表列` → `execute_join` 的 `joins` 元组（**逐字同形**）。

    为什么是这个顺序：它就是 `execute_join(joins=[(要并入的表, 对端列, 本表列)])` 的
    参数形状。命令行上每一项都能在 `join.py` 的签名里找到同名的那一格；中间再换算一次
    （比如写成 `answers.author_id = users.user_id` 再解析）就多出一处"两边理解不同"的
    地方，而它的表现是连接键接反——结果少几行，且**哪里都不报错**。

    逐项的合法性（表名、列名、亲和性、自连接）**不在这一层判**：`join._tables_of` 已经
    把这些全报成中文了。这里只判"三段分隔写对了没有"——少一段时 `execute_join` 连参数
    都拼不出来。
    """
    joins: list[tuple[str, str, str]] = []
    for spec in specs:
        parts = [part.strip() for part in spec.split(":")]
        if len(parts) != 3 or not all(parts):
            raise ValueError(
                f"--join 要写成 表:对端列:本表列（三段，用冒号分隔），收到 {spec!r}；"
                f"例：--join follows:author_id:followee_id 读作"
                f"「并入 follows，靠 follows.followee_id = answers.author_id」")
        joins.append((parts[0], parts[1], parts[2]))
    return joins


def _fields_in(node) -> list[str]:
    """谓词子树里出现的字段名（`表.列` 原样返回）。

    `Between` 也在这里（D-95 的引擎侧给谓词加了区间节点）：它只由 `--since/--until`
    的**编译期**产生，不由 `predicate.parse` 产出，但"这个谓词引用了哪些列"这个问题的
    答案与来源无关——漏掉它，`mm-relational` 的宽表/时间窗就查不出自己引用了哪一列。
    """
    if isinstance(node, (And, Or)):
        return [field for part in node.parts for field in _fields_in(part)]
    if isinstance(node, Not):
        return _fields_in(node.child)
    if isinstance(node, (Compare, InSet, Between, Contains)):
        return [node.field]
    return []


def _mm_plan_lines(plan) -> list[str]:
    """把多模型查询的**计划**打成几行：两种代价、候选数 `m`、翻转点 `m*`、选路与理由。

    这是 `mm-hybrid` 的 `--explain` 与真跑那一次**共用的唯一实现**：两处各写一遍必然漂移，
    而"漂移"的表现是"计划里说走关系先、真跑走了向量先"——两句话都对不上还都不报错。
    打印的形状与线 4 的 `_hybrid_plan_lines` 对齐（代价那一行的口径逐字相同），
    好让两条路的输出可以直接并排读。

    口径（与 `HybridPlan` 的 docstring 同一份）：`m` 是**关系侧候选数**（不是"扫了多少行"）、
    `n_live` 是**向量投影里活着的行数**（不是关系侧的行数）、`m*` 是从 `cost.py` 的两个
    常数算出来的翻转点（`m ≤ m*` 时关系先更便宜）。**三个数来自同一个 `plan` 对象**，
    不是拿同样的参数再算一遍。
    """
    return [
        f"计划：order={plan.order}（请求 {plan.requested_order}）",
        f"关系侧候选：m = {plan.m_rows} 条；向量库存活 n_live = {plan.n_live}",
        f"代价：关系先 {plan.relational_ms:.3f} ms（{plan.m_rows} 行 × pre 内核）；"
        f"向量先 {plan.vector_ms:.3f} ms（{plan.n_live} 行 × post 内核）；"
        f"翻转点 m* = {plan.crossover_rows:.0f} 行",
        f"理由：{plan.reason}",
    ]


def _mm_embedding(kind: str, library_dim: int | None) -> EmbeddingModel:
    """`mm-hybrid` 这次要用的模型：**hash 按库的维度建，bge 按模型的事实**（Task 18）。

    * `hash`：维度是**选择**（`HashingEmbedding(dim=…)`），所以按库记录的那个
      `vector_dim` 建；库里还没有向量时退回 `HASH_DIM`——那是 CLI 自己建库时的口径，
      而"这个库一条向量都没有"意味着没有第二个写入方会与它不一致。
    * `bge`：维度是**模型的事实**（`BgeEmbedding.dim` 从权重上读，构造参数里没有它），
      改不了，所以照模型建；与库不符由 `_mm_check_dim` 说清两个数（"这个库是 N 维、
      这个模型是 M 维"）。

    hash 这条路**刻意不走 `_embedding(kind)`**（那个缓存按"名字"存实例）：一个进程里
    两个不同维度的库要各建各的模型，按名字缓存会把**上一个维度的实例**递给第二个库——
    而那正是"两套维度混在一个空间里"，也就是本 Task 要治的错。
    """
    if kind == "hash":
        return _embedding_class(kind)(dim=HASH_DIM if library_dim is None else library_dim)
    return _embedding(kind)


def _mm_check_dim(model: EmbeddingModel, library_dim: int | None) -> None:
    """模型的维度与库的向量空间不符 ⇒ 报错并**说清两个数**（Task 18 判据 2）。

    这一句补的是 `_query_vector` 那句"查询向量有 N 维"**没说出来的另一半**：那句话里
    没有"是哪个模型"（维度由**模型**定的那一档只有 `bge`，而用户手上可能有好几个 bge
    变体）。两个数都要在句子里：**库的维度**与**模型的维度**。

    `library_dim is None`（库里一条向量都没有）不在这里报——那时的错是"这个库还没有向量
    投影"，不是维度不符；模型不自报维度（`dim` 取不到）也不是维度不符，那是打桩对象那一类
    实现，底下 `_query_vector` 仍会按**算出来的向量长度**校验。两条路都不静默。

    **它排在开库之前**：维度与模型名**两个都对不上**时，报的是这一句——它带两个数、
    并且直接给出下一步（"`--embedding hash` 会按库记录的 N 维建"），而模型名那句只说
    "不在同一个空间"。"维度对得上、名字对不上"那一种仍然由开库时那句话报
    （README 第 4 条命令与 `test_mm_hybrid_refuses_the_wrong_model` 钉的都是后者）。
    """
    model_dim = getattr(model, "dim", None)
    if library_dim is None or model_dim is None or model_dim == library_dim:
        return
    name = getattr(model, "model_name", None)
    who = f"{type(model).__name__}（{name}）" if name else type(model).__name__
    raise ValueError(
        f"这个库的向量空间是 {library_dim} 维，而 {who} 是 {model_dim} 维——"
        f"{type(model).__name__} 的维度由**模型**定、改不了，拿它去查这个库算出来的分是"
        f"错的而不报错。要用这个库请换与它同维的模型：`--embedding hash` 会按库记录的 "
        f"{library_dim} 维建（spec §1.2：一个库一份身份）")


def _mm_corpus_embedding(store) -> EmbeddingModel:
    """语料**写入**用哪个模型：**按库自己记的那个名字**建（库是权威，Task 18）。

    `mm-corpus-add` / `mm-corpus-update` / `mm-request --approve` 的参数表里**没有**
    `--embedding`（spec §6.1 的命令表只给它们 `--store` / `--app-db`），所以模型不能由
    用户挑——它必须与 `schema.json` 记的 `embedding.name` 一致，否则写进去的向量不在这个
    库的向量空间里，而**下一次查询会算出一个错的分而不报错**。

    三条口径：

    * 记的是 `HashingEmbedding` / **没记**（老库或 `create()` 不带 `embedding`）⇒ 用
      `--embedding hash` 的同一份构造（维度按库记录的 `vector_space_dim`）——"没记"时
      这是 CLI 自己建库时的口径，也是 `mm-hybrid` 打印「# 库记录: 未记录（老库）」那条路；
    * 记的是 `BgeEmbedding` ⇒ 照模型建（维度是模型的事实），维度不符由 `_mm_check_dim`
      说清两个数；
    * 记的是**别的名字** ⇒ 拒绝并点名：本命令没有 `--embedding` 可以覆盖它，猜一个模型
      就是往一个陌生空间里写字节。
    """
    name = store.embedding_recorded
    dim = store.vector_space_dim
    if name is None or name == "HashingEmbedding":
        model = _mm_embedding("hash", dim)
    elif name == "BgeEmbedding":
        model = _embedding("bge")
    else:
        raise ValueError(
            f"这个库记录的模型是 {name}：mm-corpus-* 与 `mm-request --approve` 的参数表里"
            f"没有 --embedding，模型只能从库记录里选，而这里只认得 HashingEmbedding / "
            f"BgeEmbedding。要写这个库请用记录里那个模型重建它，或改用能显式给 "
            f"--embedding 的命令（`--embedding hash` 会按库记录的维度建）")
    _mm_check_dim(model, dim)
    return model


def _require_store_dir(store: str) -> Path:
    """`--store` 必须是**已经存在的目录**（`mm-*` 里"要语料"的那些共用这一处）。

    为什么是一条独立检查而不是散在各命令里：`MultiModelStore.__init__` 会
    `mkdir(parents=True, exist_ok=True)`，于是"路径不存在"会变成"空库 + 退出码 0"
    而且盘上多一个空目录。同一句话在 `mm-query` / `mm-hybrid` / `mm-history` /
    `mm-workspace` 上各写一遍，就会有一天只改对三处——而 help 与错误文案正是用户
    核对"库域"的地方。

    **码是 1（`ValueError`），不是 3**（D-52 ②）：「这个路径现在不存在」是**数据状态**
    （库可能还没建、或被移走），与 doc 库 `--data-dir` 不存在同一档；而"没登录"才是
    写法问题（3）——两条由**前置状态**分开，不是由参数名分开。未登录的那条路由门
    （`_require_mm_login`）先挡，所以这里只会被已登录的调用走到。
    """
    if not Path(store).is_dir():
        raise ValueError(
            f"store 不存在：{store} —— 多模型库不会在你给的路径上顺手建一个"
            "（指向空目录时命令会静默跑出一个空结果）。先确认路径，或把库建/移到这个位置")
    return Path(store)


#: **P2 的写入口清单**（spec §8 / spec-3 §8）：五个引擎写入口，**都没有身份参数**——
#: 引擎层不鉴权，所以 P2 的判据形态不是"它抛错"，而是"**调用次数 == 0**"。
WRITE_ENTRIES = ("put_row", "put", "put_edge", "delete_many", "put_many")

#: **P2 的计数器注入点**（默认 `None` = 生产路径零成本）。用例把它设成一个 list，
#: `_open_mm_store` 就会给返回的 store 的五个写入口包上"记一笔再转调"的包装。
#: 计数器挂在**唯一的库打开入口**上，于是"鉴权门拦不住、命令层先写后拒"这件事在读数上
#: 就是一次非空 list——而不是"某个异常有没有抛"。
_WRITE_CALLS: list[str] | None = None


def _instrument_writes(store) -> None:
    """给 `store` 的五个写入口套上**调用计数**；`_WRITE_CALLS is None` 时什么都不做。

    为什么计数要包在**入口**这一层：写入口自己没有身份参数（引擎层不鉴权），所以唯一
    能证明"user 的调用一次都没走到写"的读数是**调用次数**，不是"它抛了异常"。
    包装是实例属性，**不改类、不改行为**（转调原方法，返回值原样）。

    P2 的判据同时需要**正控制**：同一个 argv 让 admin 跑（或把角色门弄坏）时必须数到
    ≥1，否则"0"可能只是"这条命令本来就不写"（恒真）。测试两侧都断，见
    `tests/test_authz.py` 的 P2 用例。
    """
    calls = _WRITE_CALLS
    if calls is None:
        return
    originals = {name: getattr(store, name) for name in WRITE_ENTRIES}

    for name in WRITE_ENTRIES:
        def counter(*args, _name=name, _original=originals[name], **kwargs):
            calls.append(_name)
            return _original(*args, **kwargs)
        setattr(store, name, counter)


#: 库记录里的模型类名 → `--embedding` 的旗标值（`_mm_corpus_embedding` 与
#: `_recorded_embedding_flag` 共用这一张表：同一个名字不许有两套解释）。
_EMBEDDING_FLAGS = {"HashingEmbedding": "hash", "BgeEmbedding": "bge"}


def _recorded_embedding_flag(store) -> str:
    """库记录的那个模型 → `--embedding` 的旗标值；认不出来 ⇒ 拒绝（不猜一个）。

    只服务 `mm-relational --statement` 那一条路（它的参数表里没有 `--embedding`）。
    与 `_mm_corpus_embedding` 的差别是**方向**：那边要一个模型对象（写路径），
    这边只要一个旗标值（交给 `_open_mm_store` 走它自己的两趟开库）。
    """
    name = store.embedding_recorded
    if name is None:
        return "hash"                     # 老库 / `create()` 不带模型：CLI 建库时的口径
    flag = _EMBEDDING_FLAGS.get(name)
    if flag is None:
        raise ValueError(
            f"这个库记录的模型是 {name}，而它只能从库记录里选（`mm-relational --statement` "
            f"的参数表里没有 --embedding）。这里只认得 "
            f"{' / '.join(_EMBEDDING_FLAGS)}：要查这个库请用能显式给 --embedding 的命令"
            f"（`mm-query` 有它），或按记录里那个模型重建库")
    return flag


def _open_mm_store(args: argparse.Namespace, *, recover: str = "truncate"):
    """`mm-*` 打开**多模型库**的唯一入口——`cli.py` 里的 `MultiModelStore(` 只许出现在这里。

    **鉴权不在这里**：门在分派层的 `_require_mm_login`（`main()` 里，排在 `_check_args`
    与任何 handler **之前**）。把它放在这里是错的——`mm-query` 会先 `parse_query`、
    `mm-history` 会先查 `--store` 是否存在，于是未登录的人先看到"你语句写错了"或
    "store 不存在"，而他要做的其实是登录（见 `_require_mm_login` 的 docstring）。

    **开库是两趟**（Task 18 的"库是权威"）：先**不带模型**开一次读它自己记的
    `vector_space_dim`（库里还没有向量 ⇒ `None`），按它建 `--embedding hash` 的模型，
    再**带上模型**开第二次——模型名那道闸写在 `MultiModelStore.__init__` 里
    （`embedding_recorded` 对 `type(embedding).__name__`），事后赋值会让它**一次都不跑**
    （G122 实测：拿类名不同的模型开一个 hash 建的库，事后赋值不报错；改成"打开时给模型"
    当场报"不在同一个空间"）。多开一次的代价实测 **3.7 ~ 5.7 ms**（5 次，中位 4.5 ms；
    真库 7410 实体 / 4115 边；整条 `mm-hybrid` 命令 0.66 ~ 0.67 s，含解释器与 numpy 启动）。

    参数表里**没有** `--embedding` 的命令（`mm-history` / `mm-ws-add` / `mm-ws-remove` /
    `mm-request` / `mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`）只开一趟：
    它把探维那次开出来的
    handle **原样交回去**（不另开第二次，也不提前关掉——调用方还要用它），所以本函数里
    `MultiModelStore(` 恰好**两处**：① 探维/唯一那一趟；② 带模型真查那一趟
    （只读诊断那第三处见下面一节）。
    `tests/test_authz.py` 数的是"每次构造是否都在**这一个函数**里"，不是字面的 0。

    ## 第三处：`recover="report"` 的只读句柄（只服务 `mm-stats`）

    `recover="report"` 时本函数**直接**返回一个 report 句柄：不取锁、不探维、不建段。
    它存在的唯一理由是**统计采集器会写盘**——`column_statistics()` 逐 kind
    `all_rows(kind)`，而 `_rows_of()` 是 `create=not p.exists()` ⇒ 在空库（或某个
    kind 从来没有行段）上会懒建 0 字节的 `<kind>.rows`。`mm-info` 的 R3 就是这个洞，
    当时只修了 `live_rows` 那一侧。report 模式的 `_rows_of()` 对缺段返回
    `_AbsentRowSegment`（只回答 0 行、**不建文件**）⇒ 采集零副作用。

    ⚠️ 它**不取目录锁**（report 模式的契约就是"一个字节都不写"，取锁会写 `LOCK` 的
    持有者记录）。所以 `mm-stats` 先用**正常**句柄拿锁读结构读数、再开这个只读句柄
    采集统计：有别的进程在写时，正常句柄那一趟就退 2 了，走不到这里。

    ⚠️ 语料**写**的那几条（`mm-request --approve` / `mm-corpus-add` / `mm-corpus-update`）
    也不在这里带模型：它们的模型按库记录的 `embedding.name` 由 `_mm_corpus_embedding`
    现建，传给 `corpus.ingest_raw`（`put` 只要向量，不要 `store.embedding`）。
    """
    from sentidb.multimodel import MultiModelStore

    # 路径检查只有一处实现（`_require_store_dir`），`mm-workspace` 用的是**同一句**：
    # 它也要 `--store`（区的 store_id、session 绑定），"已登录 + 路径不存在 ⇒ 1"必须一致。
    _require_store_dir(args.store)

    if recover == "report":
        # 只读诊断那一趟（见 docstring 的第三节）：不取锁、不探维、不建段。
        # 它是 `mm-stats` 统计采集的唯一句柄——采集器会懒建空段，正常句柄不行。
        readonly = MultiModelStore(args.store, recover="report")
        _instrument_writes(readonly)
        return readonly

    probe = MultiModelStore(args.store)
    kind = getattr(args, "embedding", None)
    if kind is None and getattr(args, "embedding_from_store", False):
        # **按库记录的那个模型**建（"库是权威"，与 `_mm_corpus_embedding` 同一条口径）。
        # 只有 `mm-relational --statement` 走到这里：它的参数表里**没有** `--embedding`
        # （`test_a26` 钉着这一点），而一条带 `SIMILAR`/`VECTOR` 的语句要模型。
        # 不静默降级成 hash：库记录的是 bge 时用 hash 算出来的分数会全变而不报错。
        kind = _recorded_embedding_flag(probe)
    if kind is None:
        # 没有 --embedding：这一趟就是唯一的一趟。P2 的计数器在**交回之前**套上，
        # 于是"这一次命令有没有真的走到写入口"对所有 `--store` 命令都可读。
        _instrument_writes(probe)
        return probe
    try:
        library_dim = probe.vector_space_dim
    finally:
        probe.close()                      # 探维的句柄一定要还
    model = _mm_embedding(kind, library_dim)
    _mm_check_dim(model, library_dim)
    store = MultiModelStore(args.store, embedding=model)
    _instrument_writes(store)
    return store


def _cmd_mm_hybrid(args: argparse.Namespace) -> int:
    """多模型查询（线 5 的 showcase）：**一个库、一个提交点，没有 content-id 桥**。

    "我关注的人写的、赞同 > 100 的回答里，和这句话最像的 10 条"——关系那一半只由
    `--follower` 与 `--min-voteup` 两个**值**给出（不是 SQL 片段、不是表名），
    向量那一半由 `--query` / `-k` 给出。三个投影同属 `--store` 这一个库，
    **所以这里没有 `--content-ids`**：没有桥要有人维护（spec §4.5）。

    **`--explain` 与线 4 那条不同，它照样要模型**：线 4 的 `explain_hybrid` 只算两种代价，
    而 `MultiModelStore.explain` 会**校验一遍查询向量**（"一份跑不起来的查询不该拿到
    一份计划"）——要校验就得先把 `--query` 编码出来。所以这里不写
    "explain 不需要模型"：那句话在线 5 是假的，照抄过来只会让 `--explain` 撞上一句
    "传了 text= 而这次打开库时没有给 embedding="。代价是 hash 那条路要多编码一次字符串，
    换来的是"explain 说的"与"真跑做的"**本来就走同一条输入校验**。

    `# 库记录:` 那一行是 Step 1 第四条口径的落点：库没记下建它的模型时**打出来**、
    不静默——把"没记录"当成错会当场打红 Task 14 迁出来的真库，当没事则回到
    "静默给噪声名次"。裁定是**开库不报错、报出来**。

    **模型的维度按库记录的那个建**（Task 18，"库是权威"）：先**不带模型**开一次库读
    `vector_space_dim`，再按它建 `--embedding hash` 的模型、**带上模型**开第二次库。
    两趟不能合成一趟：模型名那道闸在 `__init__` 里，事后赋值会让它一次都不跑
    （G122 实测）。**这两趟与身份解析都在 `_open_mm_store` 一处**（见它的 docstring）。

    **维度那一句排在开库之前**（两个闸都会响时报的是它）：它带**两个数**、并且直接给出
    下一步（"`--embedding hash` 会按库记录的 N 维建"），而模型名那句只说"不在同一个空间"。
    "维度对得上、名字对不上"那一种仍然由开库时那句话报（README 第 4 条命令就是它）。

    **本命令要求登录**（spec §1.1：`mm-*` 一律要求登录）：门在分派层的 `_require_mm_login`
    （排在 `_check_args` 与 handler 之前，所以未登录时看到的是"先登录"而不是语句错误）。
    这里只负责开库。
    """
    # **`--query` 空着 = 没有查询词，当场退 3**（T-③）。
    # 排在最前面（连库都不开）：这一句与库里的数据毫无关系，而开库要读 schema、
    # 要建模型、要打「# 库记录:」——把一句"要填查询词"埋在那后面，用户先看到的是
    # `text 必须是非空字符串`（嵌入层对**它自己那个参数**的说法）或"查询向量是零向量"
    # （空白文本的物理后果）。两句话都对，都不是他能行动的那一句。
    # 这条**不是**把必填放宽：`--query` 仍是 argparse 的必填项，空串只是另一种
    # "没填"（模板铺好、字还没输进去时发出来的正是它）。
    if not str(args.query or "").strip():
        raise UsageError(
            "`--query` 是空的：混合检索要先有一句查询词才知道'和什么最像'"
            "（空串 / 只有空格都算没填）。填一句话再发——"
            "如 `--query \"内卷\"`。\n"
            "只想按关注关系筛（不做相似排序）不需要这条命令：用 "
            "`mm-relational --kind answer --author <人>` 或 `mm-graph --seed <人>`；"
            "`mm-hybrid` 的三个投影里向量那一半**必须有查询词**，没有它就没有名次。")
    # 开库（含身份解析）只有这一个入口——handler 自己 `MultiModelStore(...)` 就是绕过鉴权。
    store = _open_mm_store(args)
    try:
        # 工作区（`--workspace` 覆盖 → current_workspace → 主工作区）：只读，**不写表**。
        # **`--follower` 要认人话**：`mm-query ... FOLLOWING` 与 `mm-graph --seed` 都先
        # 把 `url_token` 解析成主码，只有这一条命令原先直接把它当主码用 —— 后果是填
        # 主页标识时**静默 0 条**（关系侧候选 m=0），用户会以为"这人没写过"。实测：
        # `--follower dml9186` ⇒ m=0，而同一个人的 32 位主码 ⇒ m=12。
        # 解析口径与那两条**同一份**（`_UserTokens.resolve`）；找不到就明说（1），不静默。
        if args.follower:
            resolved = _UserTokens(store).resolve(args.follower)
            args.follower = str(resolved.src_id)
        ws_id, members, pin = _mm_workspace_view(args)
        if args.verify:
            report = store.verify()
            print(report)
            if not report.ok:
                # `ok` 为假 = 真的发现了缺口（`unverified` 不算：那是"我没全验"，
                # 见 `VerifyReport` 的 docstring）。发现了就不能假装成功。
                return 1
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
        # `src_id` 是行段的主键列（`PK_COLUMN`），**不是 `answer_id`**：多模型库里
        # 每种实体一张行段、主键一律叫 `src_id`，而回答表**没有** `title` 列
        # （列集见 `DEFAULT_SCHEMA["answer"]`）——要打的是正文。
        # 工作区过滤排在打分之后（`-k` 是过滤前的名次预算），`HYBRID_KIND` 就是 hybrid
        # 那条路固定的实体类型，别在这里另写一个 "answer"。
        rows = _filter_to_workspace(list(result), members, multimodel.HYBRID_KIND, ws_id)
        # D-02：区钉在 `corpus_seq` 时，**正文读那一版**（名次/向量仍是当前版的，
        # 见 `_pin_rows` 的 docstring）。`pin` 是 head 或 0 ⇒ 视图为 `None`（不改一个字节）。
        view = _pin_view(store, pin)
        if view is not None:
            print(f"# 取景：按 {_fmt_pinned_at(store, pin)} 那一版读正文"
                  "（名次与向量仍是当前版的）")
            rows = _pin_rows(store, view, rows, multimodel.HYBRID_KIND)
        for row in rows:
            print(f"{row['score']:.4f}\t{row['src_id']}\t{row.get('body_text', '')}")
        if result.exhausted:
            print(f"# 只给出 {result.returned} 条（要了 {result.k} 条）——"
                  f"库里符合关系条件的就这么多", file=sys.stderr)
        return 0
    finally:
        store.close()


def _cmd_mm_query(args: argparse.Namespace) -> int:
    """跨模型查询语言（线 5）：**`mm-relational --statement` 的别名**（D-95 的第 2 条）。

    ## 它今天是什么

    D-95 之前它的身份是"一门查询语言"；实测它**只能表达一条查询**（`FIND` 只认
    `answer`、`FOLLOWING` 必填、`WHERE` 只认 `voteup_count > 整数`），而那条查询在真库上
    大概率是 0 条（`min_voteup` 缺省 100）。于是它不再是第二个入口，而是
    `mm-relational --statement` 的**别名**：

    * 语句的编译与执行**只有一份**（`_run_statement`）；
    * 判据是"`mm-query X` 与 `mm-relational --statement X` 输出**逐字节相同**"——
      它成立的方式不是两边小心写成一样，而是**两条命令调的是同一个函数**；
    * 旧写法仍按原样工作：带 `SIMILAR`/`VECTOR` 的语句走 `_run_hybrid_statement`，
      那一段是今天这条命令的原文照搬（`# 库记录:` / 计划行 / `分数\\t编号\\t正文` 都没动）。

    ## 保留的入口差异

    `--embedding`（缺省 hash）仍然在这里：这条命令**有**它，而 `mm-relational` 的参数表
    里没有（`test_a26` 钉着）。`mm-relational --statement` 因此走"按库记录的那个模型"；
    在同一个库上两条命令拿到同一个模型，所以输出仍然逐字节相同。

    `EXPLAIN` 是**语句的一部分**（前缀），不是旗标——这样"我想要计划"这件事和语句本身
    待在一起，复制粘贴一整条就能复现。

    **本命令要求登录**（spec §1.1）：门在分派层的 `_require_mm_login`，排在
    `parse_query` 之前——未登录时看到的必须是"先登录"，不是「少了 FOLLOWING」这类语句细节。
    """
    source = _statement_source(args)
    if source is None:
        print("错误：要给一条语句（位置参数），或者用 --file 从文件读 ✓",
              file=sys.stderr)
        return 1
    return _run_statement(args, source)


def _cmd_mm_history(args: argparse.Namespace) -> int:
    """`mm-history`：某个实体的**版本序列**（spec-1 §6.2 的 `HISTORY OF <key>`）。

    ## 缺省时刻 = `head` **在这一层**

    引擎的 `read_at(seq)` 要求**显式** `seq`、不给自己定一个"默认时刻"（那会让 `head`
    有第二个来源）。`HISTORY` 的"看哪一刻"同理：不带 `--as-of` 时本命令用 `store.head`
    （= 全部已提交版本）；给了就把版本序列裁到那一刻——`seq > as_of` 的版本还没发生，
    `dead_seq > as_of` 的那一版在那一刻还活着（墓碑状态记 `null`；**`dead_seq == as_of`
    的那一版已经死了**，那一格由 `multimodel._alive_at` 一处回答）。`as_of > head`
    当场报错（与 `AS OF` 同一条：返回空集会把它伪装成"那一版什么都没有"）。

    ## `--store` 打错时**不许**顺手建一个空目录

    `MultiModelStore.__init__` 会 `mkdir(parents=True, exist_ok=True)`。所以**路径本身
    不存在**必须在**开库之前**判——这道门现在只有一份实现（`_open_mm_store` 开头那次
    `is_dir()`，**所有 `--store` 必填的 `mm-*` 共用**；哪几条必填由参数表算出来，
    判据是 `tests/test_authz.py` 的逐行命令表）：开错库会变成"零版本、退出码 0"，而且盘上
    多一个空目录。至于"目录在、但不是一个能读的库"，交给 store 自己的诊断说——
    `_load_commit` 对"有库痕迹、没有提交点"会给**两条出路**（半成品 ⇒ 删掉重建 / 真 v0
    ⇒ 从原始数据重建）；在这里另写一句"缺 commit.json" 只会把那份指引盖掉。所以这里
    只多一道"目录不存在"的门，**不复制 store 的格式诊断**（消息与 `_load_commit` 保持
    同一份）。

    ## 本命令要求登录

    `mm-history` 也带 `mm-` 前缀 ⇒ spec §1.1 的"`mm-*` 一律要求登录"覆盖到它：门是分派层的
    `_require_mm_login`（`--app-db` 定位 session，`--store` 一并校验绑定），未登录 ⇒ 3，
    **而且它排在下面那道"目录不存在"的门之前**：未登录的人不该先看到"store 不存在" ——
    那不是他此刻该处理的问题。

    ## `--as-of 0` 的完整语义归 spec-6（**BLOCKED**，登记）

    新库上 `AS OF 0` 是**空的**（第一笔提交就是 `seq = 1`）；迁移库上 `seq = 0` 是
    **回填快照** ⇒ 那时 `--as-of 0` 会列出 `seq = 0` 的基线版本。两种库今天都判不了
    "`s = 0` 等于默认读"，所以本 Task 只断"新库上为空"，完整判据 **BLOCKED·归
    spec-6**（与 T-g 的 `read_at(0)` 同一格）。

    ## 坏库说人话

    `Corrupt` 是 `ValueError` 的子类，交给 `main()` 会打成 `错误：CORRUPT：…`。这里单独
    接住它，打一句"库损坏：<原因>"并返回非零——用户看到的是一句话，不是一个栈。

    ## 输出：**默认只有人读的表**，JSON 是 opt-in（`--json`）

    * 默认：`# key:` / `# as-of:` 两行 + 表（seq / 墓碑 / 三时间轴 / 字节数 / 摘要）+ 一行
      "机器可读形态加 `--json`" 的提示。**没有**裸 JSON——那一行曾经无条件打在表后面，
      像遗留的调试输出（对脚本有用、对人是噪音），而且 `json.loads(stdout)` 会失败；
    * `--json`：**只有** JSON（`{"versions": [...]}`，单行、键序由 `sort_keys` 定死），
      `json.loads(stdout)` **整体**可解析——那是脚本唯一的用法。不混表格、不混 `#` 行。

    两种形态**共用同一份 `shown`**（版本集合相同是契约，不是巧合）。两者都只含摘要，
    **不含正文**；同一份库跑两次逐字节相同。

    时间口径分两半：**应用时间**（`created_at` / `updated_at`）**按 payload 原样显示**
    （它们描述的是用户数据发生过什么，库不替它改时区；payload 里带 `Z` 就显示 `Z`）；
    **入库时间**（`commits.log` 的 `committed_at`）是库自己的读数，按 spec-1 §6.3 的
    展示时区 `Asia/Shanghai`（`+08:00`）显示，JSON 里仍是 epoch 整数。
    """
    from dataclasses import replace as _replace

    from sentidb.identity import EntityKey

    # `Corrupt` 走模块级的那个 import（`main()` 也用同一份判断）——这里不再另 import
    # 一次：两处取同一个类对象，否则 `except Corrupt` 抓不到另一处抛的那一个。

    # 坏 kind / 坏 id 在**开库之前**报出来（它不是这个库的数据问题）
    key = EntityKey(args.kind, args.src_id)

    # 开库（含身份解析）只有 `_open_mm_store` 一个入口。**构造与主体同一处 try/finally**：
    # 构造一旦返回，任何失败路径都会 close；构造**没有返回**时 Python 不会把半构造的实例
    # 交给我们——那段清理只能是构造函数自己的责任，这里保证的是"拿到的句柄一定会还"。
    store = _open_mm_store(args)
    try:
        head = store.head
        as_of = head if args.as_of is None else args.as_of
        if as_of > head:
            # **用法错误（3），不是数据错误（1）**：越界是"你问了一个还没发生的时刻"，
            # 属于参数不合法。`mm-version --at` 与 `AS OF` 走同一条判据（`D-78`），
            # 两处必须给同一个码 —— 同一契约两个码正是本仓反复栽的那种病。
            raise UsageError(
                f"--as-of {as_of} 越过了这个库的 head={head}——`HISTORY` 只回答**已经"
                f"提交过**的时刻；不给 --as-of 就是 head")
        shown = []
        for version in store.history_of(key):
            if version.seq > as_of:            # 那一刻还没发生
                continue
            dead = version.dead_seq
            # "死没死"只有一份实现（`multimodel._alive_at`，与 `_visible_at` 同一个
            # 判据）：`dead == as_of` 的那一版**已经死了**，不是"那一刻还活着"。
            if multimodel._alive_at(dead, as_of):
                dead = None
            shown.append(version if dead == version.dead_seq
                         else _replace(version, dead_seq=dead))

        # 机器可读的那一份先算出来：两种形态**共用同一份 `shown`**（版本集合相同是契约）
        payload = [{
            "seq": v.seq, "kind": v.kind, "src_id": v.src_id, "digest": v.digest,
            "n_bytes": v.n_bytes, "dead_seq": v.dead_seq,
            "created_at": v.created_at, "updated_at": v.updated_at,
            "committed_at": v.committed_at,
        } for v in shown]

        if args.json:
            # `--json` ⇒ **只有 JSON**（不混表格、不混 `#` 说明行）：
            # `json.loads(stdout)` 必须整体成功，那是脚本唯一的用法。
            print(json.dumps({"versions": payload}, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")))
            return EXIT_OK

        # 默认形态：**只给人读的表**。那一行裸 JSON 曾经无条件打在表后面（像遗留的调试
        # 输出：对脚本有用、对人是噪音），现在是 opt-in（`--json`）。改成"表 + JSON"两种
        # 都打也不行：`json.loads(stdout)` 会失败，脚本必须自己去切最后一行。
        print(f"# key: {key.kind}/{key.src_id}")
        print(f"# as-of: {as_of}（head={head}）")
        if not shown:
            print(f"暂无版本：{key.kind}/{key.src_id}")
        else:
            rows = [[
                str(v.seq),
                "-" if v.dead_seq is None else str(v.dead_seq),
                "-" if v.created_at is None else str(v.created_at),
                "-" if v.updated_at is None else str(v.updated_at),
                # 展示层唯一时区 = Asia/Shanghai（spec-1 §6.3）；带 +08:00。
                "-" if v.committed_at is None else _fmt_time(v.committed_at),
                str(v.n_bytes),
                v.digest,
            ] for v in shown]
            for line in _table(["seq", "dead_seq", "created_at", "updated_at",
                                "入库时间", "n_bytes", "digest"], rows):
                print(line)
        print("# 机器可读形态加 --json（只输出 JSON；与上表的版本集合相同）")
        return EXIT_OK
    except Corrupt as exc:
        # 与 `main()` 那条同一个码（`EXIT_CORRUPT`）：handler 自己接住只是为了让
        # `finally` 先关库，**不许**在这里另写一个码——码表只有一份。
        print(f"库损坏：{exc}", file=sys.stderr)
        return EXIT_CORRUPT
    finally:
        store.close()


def _status_workspace_target(conn, principal_id: int, target, *, admin: bool,
                             store_id: str) -> str | None:
    """`mm-status --workspace` 的解析：与 `resolve_workspace_target` **同一套判定**。

    ## 为什么需要这一层（别的命令直接调 `resolve_workspace_target`）

    `mm-status` 是**预检**：用户要在第一眼分清"这个区读不到（权限）"与"没登录/没这个区"。
    `require_workspace_readable` 的既有文案是「是 X 的 private 区，没有共享给你」——它没有
    「权限」二字，而**未登录根本到不了这里**（门在分派层，排在所有 handler 之前）。所以
    这一层只给**读不到的区**那句加一个「权限不足：」前缀。

    ## 判定不在这里

    可读性仍然只有 `require_workspace_readable` 一处（这里只转调它），`main` 哨兵 / 空串 /
    「没有这个工作区」/「属于另一个 store」/ 大写 `MAIN` 的文案仍归
    `resolve_workspace_target`。**不复制**任何一条规则。
    """
    if target is None:
        return None
    text = str(target).strip()
    if text and text != appdb.WORKSPACE_MAIN_SENTINEL:
        row = appdb.workspace_row(conn, text, store_id=store_id)
        if row is not None:
            try:
                appdb.require_workspace_readable(conn, text, principal_id,
                                                 admin=admin, store_id=store_id)
            except UsageError as exc:
                raise UsageError(f"权限不足：{exc}") from None
    return appdb.resolve_workspace_target(conn, principal_id, target,
                                          admin=admin, store_id=store_id)


def _status_workspace_names(conn, principal_id: int, store_id: str):
    """当前身份**能枚举**的区：`(ws_id, name, 成员集)` 三元组（顺序 = `--list` 的顺序）。

    口径与 `mm-workspace --list` **同一份** `list_workspaces`：自己的（任何可见性）+
    `shared` 给自己的。admin 能**读**别人的 private 区（给 `--workspace` 时），但
    **枚举不到**它——"还在哪些区"因此只列"有人告诉过他的区"（`D-56 ⑥` 的同一形状）。
    """
    return [(str(row["ws_id"]), str(row["name"]),
             appdb.workspace_member_keys(conn, str(row["ws_id"])))
            for row in appdb.list_workspaces(conn, principal_id, store_id=store_id)]


#: **批量上限**（`mm-ws-add --ids` / `mm-status --ids` / `mm-request --approve --ids`）。
#: 写进 `--help`：没有上限的批量会让人拿 12 万行 CSV 来跑，而"一条一条读文件"本身
#: 不是瓶颈——瓶颈是每条都可能是一次配额扣账和一次网络抓取。
BULK_MAX = 1000


def _bulk_items(args, store=None) -> list[tuple[str, str]]:
    """批量键源：`--ids <文件>`（每行 `kind src_id`，或只写 id 并给 `--kind`）
    或 `--from <制品>`（`origin=rows/keys` 的行天然就是 `(kind, src_id)`）。

    三条口径写在这里，别在四条命令里各写一份：

    * **上限** `BULK_MAX`（超了 ⇒ 3，消息给出上限与"分批"的建议）；
    * **空清单 ⇒ 3**（"一批 0 条"几乎总是文件写错了，而静默成功会让人以为做过了）；
    * 行内注释（`#` 开头）跳过；写法读不懂 ⇒ 3 并给出**行号**。
    """
    from pathlib import Path as _Path

    ids_path = getattr(args, "ids", None)
    from_name = getattr(args, "from_result", None)
    if ids_path is None and from_name is None:
        raise UsageError("批量模式要给 `--ids <文件>` 或 `--from <制品>`")
    if ids_path is not None and from_name is not None:
        raise UsageError("`--ids` 与 `--from` 恰好给一个：两个都是键源，叠在一起说不清用哪个")
    items: list[tuple[str, str]] = []
    if from_name is not None:
        if store is None:
            raise UsageError("`--from` 批量模式需要先打开库")
        from sentidb import result as result_module

        source = result_module.read_result(store, from_name,
                                           allow_stale=bool(getattr(args, "allow_stale", False)))
        items = [(str(row["kind"]), str(row["src_id"])) for row in source.rows]
    else:
        target = _Path(str(ids_path))
        if not target.is_file():
            raise UsageError(f"`--ids` 指的文件不存在：{target}")
        for number, line in enumerate(target.read_text(encoding="utf-8").splitlines(), 1):
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            parts = text.split()
            if len(parts) == 2:
                items.append((parts[0], parts[1]))
            elif len(parts) == 1 and getattr(args, "kind", None) is not None:
                items.append((str(args.kind), parts[0]))
            else:
                raise UsageError(
                    f"{target}:{number} 读不懂：`{text}`（写 `kind src_id`，或只写 id 并给 --kind）")
    if not items:
        raise UsageError("这一批是空的：0 条（`--ids` 文件里没有有效行，或制品是 0 行）")
    if len(items) > BULK_MAX:
        raise UsageError(
            f"一次最多 {BULK_MAX} 条（这一批 {len(items)} 条）：分批跑，"
            f"例如先 `head -n {BULK_MAX} > 第一批.txt`。上限写死是**故意的**——"
            "每条都可能是一次配额扣账或一次网络抓取")
    return items


def _bulk_human(args, command: str, items, done: list[tuple[str, str, str]]) -> None:
    """逐条报 + 汇总一行。`done` 是 `(状态, 键, 说明)`，状态是 `ok` / `failed` / `skipped`。"""
    for state, key, detail in done:
        mark = {"ok": "✓", "failed": "✗", "skipped": "·"}[state]
        print(f"  {mark} {key}" + (f"  {detail}" if detail else ""))
    ok = sum(1 for state, _k, _d in done if state == "ok")
    failed = sum(1 for state, _k, _d in done if state == "failed")
    skipped = sum(1 for state, _k, _d in done if state == "skipped")
    print(f"# {command}：成功 {ok} / 失败 {failed}"
          + (f" / 跳过 {skipped}" if skipped else "")
          + f"（共 {len(items)} 条；上限 {BULK_MAX}）")


def _expand_status_bulk(args: argparse.Namespace) -> None:
    """`mm-status --ids/--from`：把批量键源展开成 `args.src_id`（B-2）。

    **一次只判一个 kind**：`mm-status` 的"在不在区 / 版本数"都是按 kind 算的，
    混着 kind 的批量在文案上说不清（"这 200 行里 3 条 answer 不在库"到底是哪一类）。
    混着给 ⇒ 3，并说清"按 kind 拆开跑"。
    """
    items = _bulk_items(args)
    kinds = sorted({kind for kind, _src in items})
    if len(kinds) > 1:
        raise UsageError(
            f"`--ids` 里有 {len(kinds)} 个 kind（{' / '.join(kinds)}）：`mm-status` 一次"
            "只判一个 kind——按 kind 拆成几份清单分别跑")
    if getattr(args, "kind", None) is None:
        args.kind = kinds[0]
    elif str(args.kind) != kinds[0]:
        raise UsageError(
            f"`--kind {args.kind}` 与清单里的 kind（{kinds[0]}）不一致——删掉 `--kind` "
            "或换一份清单")
    args.src_id = [src for _kind, src in items]


def _cmd_mm_status(args: argparse.Namespace) -> int:
    """`mm-status`：一批 key 的**预检**（在库 / 墓碑 / 在不在给定区 / 还在哪些区 / 版本数）。

    ## 「库里没有」不是错误（rc=0）

    这是**预检**：前端的按钮要在**点之前**说出状态（`R2 状态先于动作`）。预检报错就等于
    按钮无法先说话，所以"不在库里"是一个**答案**（`在库里：否`），不是失败。

    ## 五种状态分得开

    * **在库未加**：`在库里：是`、`版本数 ≥ 1`、目标区那一格 `否`；
    * **已在区**：目标区那一格 `是`；
    * **墓碑**：`在库里：否` **且** `墓碑：是`（`get_row` 只看活行 ⇒ "没有"与"删掉了"
      必须靠 `history_of` 分开：有版本 = 删过，没版本 = 从没存在）；
    * **还在哪些区**：只列当前身份**能枚举**的区（`_status_workspace_names`，与 `--list`
      同一份），与 `--workspace` 那一格**互不影响**（S2 钉这一条）；
    * **版本数**：`len(history_of(key))`（与 `mm-history`/`mm-version` 同一个 key、同一份
      版本账）。

    ## `--workspace`

    `main` = 主工作区 = **全库**（它不入表、没有成员行）⇒ 那一格 == `在库里`。没给
    `--workspace` 时那一格**不出现**（JSON 里是 `null`）："没问"与"问了、不在"必须可分。
    指别人的 private 区 ⇒ **3** + 含「权限」（`_status_workspace_target` 只加前缀，
    判定仍是 `require_workspace_readable`）。

    ## 只读

    不写 `app.db`（不开写事务、不提交、不写审计），不写语料库（只 `get_row` /
    `history_of`）；跑前后 `head` 与 `audit` 行数都不变（S5）。
    """
    from sentidb.identity import EntityKey

    if getattr(args, "ids", None) is not None or getattr(args, "from_result", None) is not None:
        _expand_status_bulk(args)
    if not args.src_id:
        raise UsageError(
            "要给 --src_id ID（可重复）或走批量 --ids <文件> / --from <制品>："
            "空清单不是一次预检")
    keys = [EntityKey(args.kind, src) for src in args.src_id]   # 坏 id/kind 在开库之前报

    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=args.store)
        principal_id = session.principal_id
        admin = appdb.principal_role(conn, principal_id) == "admin"
        store_id = appdb.store_id(args.store)
        target_ws = _status_workspace_target(conn, principal_id, args.workspace,
                                             admin=admin, store_id=store_id)
        target_keys = (None if target_ws is None
                       else appdb.workspace_member_keys(conn, target_ws))
        memberships = _status_workspace_names(conn, principal_id, store_id)

        store = _open_mm_store(args)
        try:
            items: list[dict] = []
            for key in keys:
                history = store.history_of(key)
                row = store.get_row(key)
                in_store = row is not None
                pair = (key.kind, str(key.src_id))
                if args.workspace is None:
                    in_workspace = None
                elif target_ws is None:
                    in_workspace = in_store          # 主工作区 = 全库
                else:
                    in_workspace = pair in target_keys
                items.append({
                    "kind": key.kind,
                    "src_id": key.src_id,
                    "in_store": in_store,
                    "tombstone": (not in_store) and bool(history),
                    "workspace": target_ws,
                    "in_workspace": in_workspace,
                    "versions": len(history),
                    "workspaces": [{"ws_id": ws_id, "name": name}
                                   for ws_id, name, members in memberships
                                   if pair in members],
                })
        finally:
            store.close()
    finally:
        conn.close()

    if args.json:
        # 与 `mm-history --json` 同一套纪律：**只有** JSON，整份可 `json.loads`。
        print(json.dumps({"items": items}, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")))
        return EXIT_OK

    # 人读形态：**一个 id 一行**（顺序 = 给入顺序；S3 钉行数）。
    entities = [f"{item['kind']}/{item['src_id']}" for item in items]
    width = max((_dw(entity) for entity in entities), default=0)
    for entity, item in zip(entities, items):
        cells = [f"在库里：{'是' if item['in_store'] else '否'}",
                 f"墓碑：{'是' if item['tombstone'] else '否'}"]
        if item["in_workspace"] is not None:
            label = target_ws if target_ws is not None else appdb.WORKSPACE_MAIN_SENTINEL
            cells.append(f"在区 {label}：{'是' if item['in_workspace'] else '否'}")
        cells.append(f"版本数：{item['versions']}")
        named = "、".join(f"{zone['ws_id']}({zone['name']})" for zone in item["workspaces"])
        cells.append(f"还在这些区：{named or '—'}")
        print(_pad(entity, width) + "  " + "  ".join(cells))
    return EXIT_OK


def _ordered_version_columns(store, kind: str, *rows: dict) -> list[str]:
    """几行的键的**并集**，按库的声明序（`store.columns_of`）排，未声明的键按名字排。

    为什么按声明序而不是按 payload 的插入序：同一份数据在两条路径上的 JSON 键序不保证
    相同，而"两次运行逐字节相同"是输出契约的一部分（`D-67` 的同一形状）。
    """
    declared = [name for name in store.columns_of(kind)
                if any(name in row for row in rows)]
    extra = sorted(set().union(*(set(row) for row in rows)) - set(declared))
    return declared + extra


def _json_cell(value) -> str:
    """表格/差异里的一格：**JSON 编码**（`null` / `"字符串"` / 数字）。

    于是空串与 NULL 分得开（`""` vs `null`）、换行与引号不会破坏"一行一格"。
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _row_at_seq(store, seq: int, key):
    """`AS OF seq` 时这个身份的那一行；读不到/不可见 ⇒ `None`。

    单独一层只为让"上一版"的取数与"可见那一版"走**同一个引擎口**（`read_at`）——
    在这里写 `get_row`（默认读 = 最新版）会让差异永远是空的，而且**不报错**。
    """
    return store.read_at(seq).get_row(key)


def _cmd_mm_version(args: argparse.Namespace) -> int:
    """`mm-version`：某一刻**可见的那一版**的列值 + 与**上一版**的差异。

    ## `--at` 是一个**时刻**，不是"第 N 版"

    缺省 = `store.head`；`--at SEQ` ⇒ 用 `store.read_at(SEQ).get_row(key)`（引擎 `AS OF`
    的**同一个谓词**，不另写一份）。所以 `--at` 落在两版之间时给的是"那一刻可见的那一版"
    ——与 `mm-history --as-of` 的口径一致。`> head` ⇒ **3**（`AS OF` 只回答已提交的时刻；
    返回空集会把"这个时刻还没发生"伪装成"这一版什么都没有"）。

    ## 三种"看不到"分得开

    * **实体从没存在过**（`history_of` 空）⇒ **1**（数据错误，不是"这一刻没有"）；
    * **`--at` 早于第一版**（如 `--at 0`）⇒ **0**，说清"那一刻还没有它的任何版本"
      （空序列是一个答案：`mm-history --as-of 0` 同一条口径）；
    * **那一版已死**（墓碑）⇒ **0**，说清死在哪个 seq——实体存在、这一刻读不到，
      与"从没存在"不是一回事。

    ## 差异只列**变了**的列，旧值来自**上一版**

    上一版 = `history_of` 里排在可见那一版**之前**的那一条（按 seq 升序；同一 seq 内按
    行号升序的既有口径）。旧值走 `read_at(上一版的 seq).get_row`——**不是**当前 head 的
    那一行（拿 head 当旧值会让两版之间的差异整个消失，V3 钉这一条）。

    ## 只读

    与 `mm-status` 同一条：不写 `app.db`、不写语料库；`head` 与 `audit` 行数不变（V6）。
    """
    from sentidb.identity import EntityKey

    key = EntityKey(args.kind, args.src_id)
    store = _open_mm_store(args)
    try:
        head = int(store.head)
        at = head if args.at is None else int(args.at)
        if at < 0 or at > head:
            raise UsageError(
                f"--at {at} 不在这个库的已提交范围里（0 ≤ --at ≤ head={head}）："
                "`AS OF` 只回答**已经提交过**的时刻；不给 --at 就是 head")
        versions = store.history_of(key)
        if not versions:
            raise ValueError(
                f"{key.kind}/{key.src_id} 从没入过库（版本账里没有它的任何版本）："
                "先 `mm-corpus-add` 入库，或核对 kind/src_id")

        view = store.read_at(at)
        row = view.get_row(key)
        visible = None
        for index, version in enumerate(versions):
            if version.seq <= at:
                visible = index
        version = None if visible is None else versions[visible]

        if row is None:
            # 两种"这个时刻看不到"：还没出生 / 已经死了。都**不是** 1（实体存在）。
            if version is None:
                note = (f"那一刻还没有这个实体的任何版本"
                        f"（第一版在 seq={versions[0].seq}）")
                dead_seq = None
            else:
                dead_seq = version.dead_seq
                note = f"该时刻不可见：实体在 seq={dead_seq} 被删（墓碑）"
            if args.json:
                print(json.dumps({"key": f"{key.kind}/{key.src_id}", "at": at,
                                  "head": head, "version_seq": None,
                                  "n_versions": len(versions), "columns": None,
                                  "previous_seq": None, "changed": [],
                                  "dead_seq": dead_seq, "note": note},
                                 ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")))
                return EXIT_OK
            print(f"# key: {key.kind}/{key.src_id}")
            print(f"# at: {at}（head={head}）")
            print(f"# 版本数：{len(versions)}")
            print(f"# {note}")
            return EXIT_OK

        columns = _ordered_version_columns(store, key.kind, row)
        previous = None if visible is None or visible == 0 else versions[visible - 1]
        previous_row = None if previous is None else _row_at_seq(store, previous.seq, key)
        changed = []
        if previous is not None and previous_row is not None:
            for name in _ordered_version_columns(store, key.kind, row, previous_row):
                old = previous_row.get(name)
                new = row.get(name)
                if old != new:
                    changed.append({"column": name, "old": old, "new": new})

        if args.json:
            print(json.dumps({
                "key": f"{key.kind}/{key.src_id}", "at": at, "head": head,
                "version_seq": version.seq, "n_versions": len(versions),
                "columns": dict(row),
                "previous_seq": None if previous is None else previous.seq,
                "changed": changed, "dead_seq": None, "note": None,
            }, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            return EXIT_OK

        print(f"# key: {key.kind}/{key.src_id}")
        print(f"# at: {at}（head={head}；这一版是 seq={version.seq}）")
        print(f"# 版本数：{len(versions)}")
        for line in _table(["列", "值"],
                           [[name, _json_cell(row.get(name))] for name in columns]):
            print(line)
        if previous is None:
            # 第一版**没有上一版**：既不说"上一版（seq=当前版）"（那是假的），也不留空。
            print(f"# 与上一版的差异：这是第一版（seq={version.seq}）")
        else:
            print(f"# 与上一版（seq={previous.seq}）的差异：")
            if changed:
                for item in changed:
                    print(f"{item['column']}  {_json_cell(item['old'])} → "
                          f"{_json_cell(item['new'])}")
            else:
                print("（没有列变化）")
        return EXIT_OK
    finally:
        store.close()


def _cmd_mm_info(args: argparse.Namespace) -> int:
    """`mm-info`：**多模型库**的库信息（库域 = `--store`）。

    ## 输出字段（判据按字段逐个断，不按整行 TextMatch）

    * `库路径：`：这次打开的库目录（`store.path`）；
    * `store_id：`：`sha256(库绝对路径)[:12]`（与 `workspace.store_id` / `request.store_id`
      同一个哈希；`mm-info` 是最自然的落点——否则用户与判据要自己算一遍才知道
      "这个库的 store_id 是哪个"）；
    * `head：`：**已提交**的最大 `seq`（从提交点读，不用 `next_seq - 1` 反推——允许空洞）；
    * `next_seq：`：下一个要发的号（同样只从提交点读）；
    * `活行 <kind>：N`：**每个 kind** 一行，活行数 = `store.live_rows(kind)`
      （已提交且未被墓碑遮住的行；只读段偏移表与已提交墓碑，不物化整表、**缺段文件
      不会懒建**——空库上跑完不许多一个 0 字节 `<kind>.rows`）；
    * `索引数：N`：这个库**声明过的二级索引**总数（`indexed_columns` 之和；主键索引
      无条件维护，不在这条读数里）；
    * `向量模型：X`：**`store.embedding_recorded`** 的读数（建库时写进 `schema.json` 的那个
      模型名；老库没有这一段 ⇒ 「未记录（老库）」）。**不是**这次开库给的 `--embedding`：
      问的是"这个库记着什么"，不是"你这次带了什么"；
    * `向量维度：N`：**`store.vector_space_dim`** 的读数（第一条向量定下的那个数；
      `None` ⇒ 「库里还没有向量」）。**不写 0**：0 是一个维度，`None` 是"还没有"，两者
      混成一句之后，页面上就再也分不清"空库"与"零维库"了。

    后两行与前面几行同一个纪律：**既有 API 的读数**，命令这边一个数都不算
    （算一遍就有第二份真值）。顺序也定死：新行只加在末尾，前面几行的次序与措辞不动
    （`tests/test_authz.py` 与 P21 的判据逐行钉着它们）。

    **只读**：一个字节都不写（不开写事务、不提交、不动 `app.db`，也不懒建空段文件）。
    `kind` 的集合与顺序来自 `store.kinds()`（`schema.json` 的声明序，不是写死的表）。
    """
    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）
    try:
        library = str(store.path)
        store_key = appdb.store_id(library)
        head = int(store.head)
        next_seq = int(store.next_seq)
        kinds = store.kinds()
        live = {kind: store.live_rows(kind) for kind in kinds}
        indexes = sum(len(store.indexed_columns(kind)) for kind in kinds)
        # 两行**既有 API 的读数**（`tests/test_cli.py` 的 MI-1 钉着「与属性逐字相等」）：
        # 在 `close()` 之前取出来——关掉的句柄上读这两个属性是另一件事（`commit.json`
        # 已经放掉了），而那正是"读出来的值与开库时不一样"的坑。
        model = store.embedding_recorded
        dim = store.vector_space_dim
        # 缺陷判据要用**开着的** store（ll_rows / 向量账 / 版本索引），所以在这里算；
        # 它不是"命令这边再算一遍"——defects.defect_sets 就是 mm-relational --defect
        # 与人类那行「缺陷：」用的**同一个函数**。
        # S-14：缺陷读数**两路共用一份、都在 close() 之前算**——以前 JSON 在关库前算、
        # 人读在关库后算，读到的是两个不同时刻的句柄状态（而"仪表盘那个数"与"筛出来的
        # 行数"同源是 N-05 的唯一判据）。
        from sentidb import defects as _defects_shared

        defect_index = _defects_shared.defect_sets(store)
        defects_json = {code: len(keys) for code, keys in defect_index.items()
                        if isinstance(keys, set)}
    finally:
        store.close()
    if args.json:
        # T-20：与人类那几行**同一份读数**，扁平一层（不套 {"data": …}）。
        _json_out("mm-info", store=library, store_id=store_key, head=head,
                  next_seq=next_seq, live={str(kind): int(live[kind]) for kind in kinds},
                  indexes=int(indexes), embedding=model, vector_dim=dim,
                  defects=defects_json)
        return EXIT_OK
    print(f"库路径：{library}")
    print(f"store_id：{store_key}")
    print(f"head：{head}")
    print(f"next_seq：{next_seq}")
    for kind in kinds:
        print(f"活行 {kind}：{live[kind]}")
    print(f"索引数：{indexes}")
    print(f"向量模型：{model or '未记录（老库）'}")
    print(f"向量维度：{dim if dim is not None else '库里还没有向量'}")
    # 缺陷（M3c / N-05）：**行级**三个数，与 `mm-relational --defect` 的筛选**同一个函数**
    # （`defects.defect_sets`）算出来。`悬空` 后面带逐列明细——"点一个数进去看那一批"要求
    # 仪表盘那个数与筛出来的行数相等，所以这里的 831 与 `--defect dangling` 的条数必须同源。
    from sentidb import defects as _defects

    dangling_counts = _defects.dangling_columns(defect_index)
    detail = ("；其中 " + " / ".join(f"{name} {count}" for name, count in dangling_counts)
              if dangling_counts else "")
    if _anonymous_principal(args):
        # N-09 的要求：**匿名能做的事要能从输出里看出来**。只加在末尾，登录路径不动。
        print("# 当前身份：匿名（只读）：没有登录凭据也能看这几条只读命令；"
              "写操作与需要「当前用户 / 当前区」的命令仍然要求登录")
    print(f"缺陷：无向量 {len(defect_index['no_vector'])} / "
          f"悬空 {len(defect_index['dangling'])}（按行{detail}）/ "
          f"多版本 {len(defect_index['multi_version'])}")
    return EXIT_OK


def _json_out(command: str, **fields) -> None:
    """治理面的 `--json` 输出口（T-20）：**扁平一层**，与既有那些 `--json` 同一套编码。

    信封里只有 `command`（"这一行是谁打的"）加上命令自己的键——**不套** `{"data": …}`：
    既有 33 条 `--json` 全是扁平的，多一层就是第 34 种形状，而"统一格式"只有一种做法。
    编码照旧（`ensure_ascii=False` / `sort_keys=True` / 紧凑分隔符）：`json.loads(stdout)`
    必须整体成功，那是脚本唯一的用法。
    """
    print(json.dumps({"command": command, **fields},
                     ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _event_scope(store, event_id: str) -> dict:
    """`--event E-001` → 已签字事件的**成员键集**（T-12 的唯一判定点）。

    `mm-event` / `mm-relational --event` / `mm-agg --event` 三处都调它：

    * 号不认识（含"候选摘要"那种 12 位 hex）⇒ 3，消息给出两条出路（`--from` 或先签字）；
    * 事件已撤回 ⇒ 3（撤回的事件不再用于条件，但记录与制品保留）。

    返回 `{"event_id", "name", "members": set[(kind, str(src))], "version"}`。
    成员取自 `eventstore.member_keys`（与 `mm-event` 打印的**同一份**），所以"事件成员数"
    与"关系查询匹配数"不可能是两套口径。
    """
    from sentidb import eventstore

    try:
        record = eventstore.read_record(store, event_id)
    except eventstore.EventError as exc:
        raise UsageError(
            f"{event_id} 不是签字过的事件（它可能是一次聚类出来的候选摘要）。"
            "要么用 `--from <候选制品>` 直接查候选，"
            "要么先 `mm-event-sign --from <候选制品> --name …` 把它签字") from exc
    if record.get("withdrawn"):
        withdrawn = record["withdrawn"]
        raise UsageError(
            f"{record['event_id']} 已在 {withdrawn['at']} 被 {withdrawn['by']} 撤回"
            + (f"（{withdrawn['reason']}）" if withdrawn.get("reason") else "")
            + "：撤回的事件不再用于条件，但记录与制品都保留着")
    members = {(kind, str(src)) for kind, src in eventstore.member_keys(store, record["event_id"])}
    return {"event_id": record["event_id"], "name": record.get("name"),
            "members": members, "version": int(record["versions"][-1]["version"])}


def _relational_summary_column(columns: tuple[str, ...]) -> str | None:
    """列表模式那一列**摘要**：第一个存在的（`title` / `body_text` / `excerpt` / `headline`）。

    顺序是固定的：`title` 最能说明"这条是什么"，没有标题才退回正文/摘要/小标题。
    一个都没有 ⇒ `None`（那时表里只有 `src_id`，并把列名清单打出来——**不许**为了凑一列
    去编一个"（无摘要）"的值，那会让"没有这一列"和"这一列是空的"看起来一样）。
    """
    for candidate in ("title", "body_text", "excerpt", "headline"):
        if candidate in columns:
            return candidate
    return None


def _order_value(value):
    """`--order src_id` 的排序键：**数字优先**（`1001 < 1002 < 999`，不是字符串序）。

    多模型库的主键是**文本**（`member.src_id` 也是文本），但 kind 的主码大多是十进制数字
    ——按字符串排会把 `999` 排到 `1001` 后面，而用户看到的是"顺序乱了"，不是"排序方式
    不同"。非数字主键（`user` 是 32 位 hex）退回字符串序：两类混在一起时数字在前、
    字符串在后，是稳定的（`(0, int)` 与 `(1, str)` 不会互相比较）。

    **先判掉「一定不是数字」的那一类**：纯 ASCII 字母数字串里带字母的（hex 主码就是它）
    `int()` 必失败（`int()` 只收数字/空白/正负号/下划线）。不先判的话，126,308 条 hex id
    就是 126,308 次 `ValueError`——实测同一批值 0.115 s，先判之后 0.043 s。这一句只否定
    `int()` 明确不收的字符，所以 `(0,int)` / `(1,text)` 的分档与原来**逐条相同**（数字串、
    `"+1"`、`" 1"`、`"1_0"`、全角数字都仍走 `int()`）。
    """
    text = str(value)
    if text.isascii() and text.isalnum() and not text.isdigit():
        return (1, text)
    try:
        return (0, int(text))
    except ValueError:
        return (1, text)


# ---------------------------------------------------------------- `mm-relational` v2（D-95）
#
# 这一段补的五个维度（`--since/--until` / `--where` / `--join` / `--select` / `--json`）
# 每一条都指着一处**现成实现**，没有第二份：
#
# | 维度 | 复用的现成实现 |
# |---|---|
# | 时间窗 | `mmcmd.events._day_bounds`（Asia/Shanghai 自然日、含首含尾）+ `predicate.Between` |
# | 谓词 | `predicate.parse`（本文件只补裸列名的命名空间，谓词语法一个字不重写） |
# | 取数 | 无条件 + 默认序 + `--limit>0`：主键索引快路（`scan_index(…, limit=offset+limit)`，见 `_relational_fast_scan_limit`）；其余 `relational.executor.execute`（主码等值快路径 / 区间索引 / 全表扫都在它里面） |
# | 宽表 | `relational.join.execute_join` |
# | 渲染 | 一处：表与 `--json` 的列名、行**同源**（不各算一次） |
#
# 三个常量都是**契约**，不是排版：
#
# * `MISSING_CELL`（`∅`）是"这个 kind 没有这一列"，与"这一格是空的"（`—`）分开；
# * `REPORT_PREFIX`（`#!`）让说明行与数据行**语法可分**。既有的下游（`test_admin_read._rel_rows`、
#   `test_workspace_pin._rel_rows`）一律用 `line.startswith("#")` 过滤，所以 `#!` 仍然被
#   它们吃掉——这次改动是加法，不是重命名；
# * `RELATIONAL_MAX_ROWS` 是 `--limit` 的闸（spec §3.4）：超了**当场 3**，而且判在
#   打开库之前，所以"没开始取数"是可核对的（`store.row_reads` 一个都不涨）。

MISSING_CELL = "\u2205"
REPORT_PREFIX = "#!"
RELATIONAL_MAX_ROWS = 10000
#: `--random` 的**缺省种子**（N-07）：写死一个值，同一份库、同一组参数两次跑逐行相同。
#: 要另一个样本就 `--random-seed N`——「随机」问的是「取哪几条」，不是「每次都不一样」。
DEFAULT_RANDOM_SEED = 20261114
RELATIONAL_MAX_KINDS = 6

#: 谓词里不是列名的标识符（`and` / `or` / `not` / `in` 在 `predicate` 里也是 ident）。
#: 这些**裸标识符不是列名**：`_qualify_bare_where` 不许给它们补 `kind.` 前缀。
#: `contains` 是 T-03 的字面检索运算符（`predicate.Contains`）——漏了它，
#: `body_text contains "内卷"` 会被补成 `answer.body_text answer.contains "内卷"`，
#: 而那句话会把一个能用的语法读成"解析失败"。
_WHERE_NOT_COLUMN = frozenset({"and", "or", "not", "in", "contains",
                               "true", "false", "null"})

#: `--order` 的**既有别名**：`mm-relational` 第一天就把 `voteup` 指的是 `voteup_count`。
#: 别名表只在这里一份（`--order voteup` 与 `--order=-voteup` 都走它）。
_ORDER_ALIASES = {"voteup": "voteup_count"}


def _relational_kinds(requested) -> list[str]:
    """`--kind` 的两种写法（`--kind a b` / `--kind a --kind b`）压平成一份。

    **复用 `mmcmd.events._flatten_kinds`**：同一个参数形状两处各有一种读法，迟早会
    一处收一处不收。这里不重写那份压平逻辑（plan T6 的原话）。
    """
    from sentidb.mmcmd.events import _flatten_kinds

    flat = _flatten_kinds(requested)
    return [] if flat is None else [str(item) for item in flat]


def _split_column_arguments(values, *, what: str) -> list[str]:
    """`--select a, b` 与 `--select a --select b` 归一成列名列表（两种写法都收）。"""
    out: list[str] = []
    for value in values or []:
        for part in str(value).split(","):
            text = part.strip()
            if not text:
                raise UsageError(
                    f"{what} 里有空的列名（收到 {value!r}）：要么删掉逗号，要么写一个列名")
            out.append(text)
    return out


def _columns_per_kind(store, kinds) -> dict[str, tuple[str, ...]]:
    return {kind: tuple(store.columns_of(kind)) for kind in kinds}


def _columns_report(kinds, columns) -> str:
    """逐 kind 分组列一遍列集（报"没有这一列"时**要给出可用的**）。"""
    return "；".join(f"{kind}：{' / '.join(columns[kind])}" for kind in kinds)


def _resolve_column(name: str, kinds, columns, *, what: str, outer=()) -> str:
    """把用户写的列名规范成 `kind.列`（spec §3.2 的四条规则，**唯一一份**）。

    1. 写了 `kind.列` ⇒ 只核对（kind 不在本次查询里 ⇒ 3；列不在该 kind ⇒ 3）；
    2. 裸列名在**恰好一个** kind 里有 ⇒ 补那个（这是上下文，不是猜）；
    3. 在**多个** kind 里都有 ⇒ **3**，消息列出全部候选；
    4. 一个都没有 ⇒ **3**，消息逐 kind 列出列集。

    规则 3 刻意不"取第一个"：猜了就是"语法过了、结果不对"。
    `outer` 是 `--join` 带进来的表：`--select user.name` 里的 `user` 不在 `kinds` 里，
    但它是**声明的**连接表，所以合法（列在不在由 `execute_join` 说话，那一层拿的是
    库自己声明的列）。
    """
    text = str(name).strip()
    if not text:
        raise UsageError(f"{what} 里的列名不能是空的")
    if "." in text:
        table, _, column = text.partition(".")
        if table in outer:
            return text
        if table not in kinds:
            raise UsageError(
                f"{what} 里的 `{text}`：`{table}` 不是这次查询的 kind"
                f"（这次是 {' / '.join(kinds)}）")
        if column not in columns[table]:
            raise UsageError(
                f"{what} 里的 `{text}`：`{table}` 没有 `{column}` 这一列"
                f"（它的列：{' / '.join(columns[table])}）")
        return f"{table}.{column}"
    holders = [kind for kind in kinds if text in columns[kind]]
    if not holders:
        raise UsageError(
            f"{what} 里的 `{text}` 不是这些 kind 的列：" + _columns_report(kinds, columns))
    if len(holders) > 1:
        raise UsageError(
            f"{what} 里的裸列名 `{text}` 有歧义：它在 {' / '.join(holders)} 里都有——"
            f"候选是 {' / '.join(f'{kind}.{text}' for kind in holders)}。"
            "跨类查询要写成 `kind.列`（猜一个 kind 就是'语法过了、结果不对'）")
    return f"{holders[0]}.{text}"


def _qualify_bare_where(text: str, kind: str) -> str:
    """把谓词里**每一处裸列名**补成 `kind.列`。

    **这不是解析谓词**：只重写词法单元（`predicate._tokenize` 是那份词法），补完的原文
    仍然整段交给 `predicate.parse` —— 谓词的语法与语义仍然是那**一份**。
    补哪个 kind 都不影响答案（`_rewrite_fields` 会按当前 kind 再写一遍），
    它只影响"能不能过 `parse` 这一关"。
    """
    from sentidb import predicate as _predicate

    tokens = _predicate._tokenize(text)
    pieces: list[str] = []
    last = 0
    for token in tokens:
        if token.kind != "ident" or "." in token.value:
            continue
        if token.value.lower() in _WHERE_NOT_COLUMN:
            continue
        pieces.append(text[last:token.pos])
        pieces.append(f"{kind}.{token.value}")
        last = token.pos + len(token.value)
    pieces.append(text[last:])
    return "".join(pieces)


def _rewrite_fields(node, kind: str):
    """把谓词里的每个字段改写成 `kind.列`（**只改命名空间，不改语义**）。

    跨类查询要对每个 kind 各跑一次 `executor.execute`，同一个谓词在不同 kind 上的字段
    前缀必须是**那个 kind** 的名字——否则执行器会拿 `answer.x` 去 `article` 的行上取值，
    报一句"这一行里没有 answer.x"（真话，但指向的是本层的实现细节）。
    列**在不在**这个 kind 里由 `_check_where_columns` 先判，所以这里不再判。
    """
    if isinstance(node, Between):
        return Between(f"{kind}.{node.field.split('.')[-1]}", node.low, node.high)
    if isinstance(node, Compare):
        return Compare(f"{kind}.{node.field.split('.')[-1]}", node.op, node.value)
    if isinstance(node, InSet):
        return InSet(f"{kind}.{node.field.split('.')[-1]}", node.values, node.negated)
    if isinstance(node, Contains):
        # 字面检索（T-03）：只改命名空间，`text` 原样（子串匹配与 kind 无关）。
        return Contains(f"{kind}.{node.field.split('.')[-1]}", node.text)
    if isinstance(node, And):
        return And(tuple(_rewrite_fields(part, kind) for part in node.parts))
    if isinstance(node, Or):
        return Or(tuple(_rewrite_fields(part, kind) for part in node.parts))
    if isinstance(node, Not):
        return Not(_rewrite_fields(node.child, kind))
    raise UsageError(
        f"谓词里出现了本层不认识的节点（{type(node).__name__}）——"
        "它不是 `predicate.parse` 的产物，本层无法把它改写成某个 kind 的命名空间")


def _check_where_columns(node, kinds, columns, *, where_text: str, what: str = "--where") -> None:
    """谓词里的每一列必须在**每个**选中的 kind 里都存在（否则 3）。

    这是跨类查询唯一诚实的口径：谓词是**行条件**，一个 kind 没有这一列时，
    "不满足条件"与"没这一列"在读数上分不开。需要按"只有 answer 才有的列"过滤时，
    请只查 answer。
    """
    for field in _fields_in(node):
        column = field.split(".")[-1]
        missing = [kind for kind in kinds if column not in columns[kind]]
        if not missing:
            continue
        owners = [kind for kind in kinds if column in columns[kind]]
        # 一个 owners 都没有时**不许**用 `next(...)`：那会在一个"本来要报用法错误"的
        # 分支里抛 StopIteration（traceback，而不是 3）。`--from` 一份窄制品时
        # 这一格真的会发生（制品只有 `src_id`，而 `--where` 点了一个库列）。
        hint = (f"只查有这一列的那一类：--kind {owners[0]}" if owners
                else f"这次的 {' / '.join(kinds)} 里**没有一类**有这一列")
        raise UsageError(
            f"{what} 里的 `{column}` 在 {' / '.join(missing)} 里没有这一列——"
            f"谓词是**行条件**，跨类查询要求每一列在每一个 kind 里都有"
            f"（这次是 {' / '.join(kinds)}）。{hint}（原文：{where_text}）")


def _where_node(text: str, kinds, columns, *, check_columns: bool = True):
    """`--where` → 一个谓词节点（**先原文、不行再补前缀**，与 `querylang` 同一套做法）。

    `check_columns=False` 只服务 `--from`：列**在不在这份制品里**由
    `_records_from_result` 判（它要给的是"制品没有这一列，不会当成全不匹配"那句），
    而 `columns` 那一份是**库**的列集——拿它先拦会把话说错。
    """
    checked = str(text).strip()
    if not checked:
        raise UsageError("--where 不能是空串（要'无条件'就别给这个参数）")
    try:
        node = parse_predicate(checked)
    except ValueError as first:
        qualified = _qualify_bare_where(checked, kinds[0])
        if qualified == checked:
            raise UsageError(
                f"--where 解析失败：{first}（原文：{checked}）") from None
        try:
            node = parse_predicate(qualified)
        except ValueError as exc:
            raise UsageError(
                f"--where 解析失败：{exc}（原文：{checked}；把裸列名补成 "
                f"`{qualified}` 之后仍然读不出来）") from None
    if check_columns:
        _check_where_columns(node, kinds, columns, where_text=checked)
    return node


def _window_node(column: str, lo: float, hi: float):
    """时间窗 → **一个** `Between` 节点（左闭右开，与 `scan_index(low, high)` 逐字相同）。

    "含首含尾"由 `mmcmd.events._day_bounds` 翻成 `[lo, hi)`；这里只把"没有下界 / 没有
    上界"翻译成节点端的 `0` / `None`：

    * 只给 `--until` ⇒ 下界 `0`（epoch 秒的自然下界；`executor._bounds_of` 对 `<` 用的
      也是 0 这个约定），于是索引区间仍然是**一个**区间；
    * 只给 `--since` ⇒ 上界 `None`（`scan_index(…, high=None)` 的显式无上界）。

    写成两个 `Compare` 的 `And` 会让下推只取一支 ⇒ `row_reads` 随合取支顺序在 58/29
    之间跳（spec §2.6 的实测）。`Between` 是**一个**节点，所以那个现象在这里不存在。
    """
    low = 0 if not math.isfinite(lo) else int(lo)
    high = None if not math.isfinite(hi) else int(hi)
    return Between(column, low, high)


def _window_readings(lo: float, hi: float) -> dict:
    """`--json` 的 `window`：键**逐字沿用 `mm-timeline --json`**（spec §3.5 第 1 条）。

    两个命令的窗口因此可以逐值对拍，"含不含 4-30"永远只有一个答案。
    """
    from sentidb.mmcmd import events as _mm_events

    return {
        "from": None if not math.isfinite(lo) else float(lo),
        "to": None if not math.isfinite(hi) else float(hi),
        "until_inclusive": True,
        "timezone": _mm_events.TZ_NAME,
        "utc_offset": _mm_events._utc_offset_text(),
    }


def _looks_like_identity_id(text: str) -> bool:
    """32 位 hex ⇒ 身份 id 的形态（`author_id` / `src_id` 都是这一种）。"""
    import re

    return re.fullmatch(r"[0-9a-fA-F]{32}", str(text)) is not None


def _author_value(store, kind: str, token: str) -> tuple[str, str | None]:
    """`--author` 的取值 → `(过滤值, 一句说明或 None)`（集成 §4.5 的第 ① 条缺陷）。

    ## 修的是什么

    实测（真库 `_scratch/bge/mm`）：同一个人的两个写法给出两个答案——
    `--author 018591f0a41ff6ffcdf9b634a39eabd9`（32 位 hex，`D-76` 裁定 `author_id` 就存它）
    ⇒ **12 条**；`--author 35-92-93-8`（他的 `url_token`，而 `--help` 说"收主页标识"）
    ⇒ **0 条且退 0**。同型的缺陷在 `mm-hybrid --follower` 上已经修过（`_UserTokens.resolve`）。
    修法两边一致：**`url_token` 被解析成主码**，于是两种写法是同一个过滤。

    ## 三步，顺序是承重的

    1. 这个值**直接**能在 `author_id` 里出现 ⇒ 就用它（不查用户表：`url_token` 与主码
       同形的那种库——比如装载器 schema 之前的老库——走的就是这一条）；
    2. 否则按 `url_token` / 主码解析成一个用户（`_UserTokens.resolve` 的**同一套**两步），
       拿它主码当过滤值；
    3. 两条都不中 ⇒ **仍按原值过滤（= 0 行）**，但**必须带回一句说明**：
       "这个值既不是任何 `author_id`，也不是任何 `user` 的 `url_token` / 主码"。

    ## 第 3 步为什么不退 3

    因为 `--author` 是一个**内容过滤**，不是身份解析命令：`--author ghost` 的诚实答案就是
    "没有这个作者写的行"。§4.5 要禁的是**静默**——写 `url_token` 的人和写 hex 的人拿到
    同一个 0 而没有任何话可读。修好第 2 步之后那种静默已经没有了：能解析的都解析了，
    解析不了的在说明行里被点名。退 3 会把"这一页没有内容"变成"你的查询写错了"，
    而那对网页（它把非 0 当错误块）与脚本都是错的方向。
    """
    wanted = str(token).strip()
    if not wanted:
        raise UsageError("--author 不能是空串")
    if "author_id" in store.indexed_columns(kind):
        # 第 1 步问的只是「`author_id` 这一列里有没有这个值」——它不需要**那一行**，
        # 所以不该把整张表解析成 dict：`answer` 8410 行 × 9.8 KB 只为回答一个是/否。
        # 索引里这个值恰好是**一段连续区间**：键是 `(kind, _sort_key(值), src_id)`，
        # 文本族的 `_sort_key` 就是原值本身，而 `wanted + "\x00"` 是它在字典序里的
        # **直接后继**（没有哪个非空后缀排在 `\x00` 之前）⇒ `[wanted, wanted + "\x00")`
        # 恰好等于「值 == wanted」，半开区间口径与 `multimodel._graph_candidates` 同一套。
        # `scan_index` 自己会跳过指向墓碑行的索引项，所以它给的活行口径与 `all_rows` 相同。
        try:
            hit = store.scan_index(kind, "author_id", wanted, wanted + "\x00")
        except ValueError:
            # 端点与这一列不在同一个类型族（比如 `--author 12345` 全是数字、而这一列存的是
            # 文本 hex）：索引里就没有这个值。这里**不**把类型族检查的报错抛出去——
            # `--author` 的契约是"没有这个作者的行"，第 3 步会给那句说明。
            hit = []
        if not hit and wanted.isdigit() and wanted == str(int(wanted)):
            # 这一列若被存成**整数**（自定义 schema 能这么建），它的索引键是 `_sort_key(int)`
            # = 位数前缀 + 十进制数字，与文本端点不同族——上面那一扫必然空。旧实现比的是
            # `str(row.get("author_id")) == wanted`，对 `007` 这种带前导零的写法**不**成立，
            # 所以这里只在 `wanted` 是整数的规范写法时补问一次整数区间，口径才逐字相同。
            try:
                hit = store.scan_index(kind, "author_id", int(wanted), int(wanted) + 1)
            except ValueError:
                hit = []
        if hit:
            return wanted, None
    else:
        # 这个 kind 没声明 `author_id` 索引 ⇒ 退回原来的整表扫（结果一模一样，只是慢）：
        # 没有索引不是"查不到"的理由。
        for _key, row in store.all_rows(kind):
            if str(row.get("author_id")) == wanted:
                return wanted, None
    if _looks_like_identity_id(wanted):
        return wanted, None
    try:
        resolved = _UserTokens(store).resolve(wanted)
    except ValueError:
        return wanted, (
            f"{REPORT_PREFIX} --author {wanted!r} 既不是 {kind}.author_id 里的任何值，"
            f"也不是任何用户的 url_token / 主码 ⇒ 这一条过滤命中 0 行"
            f"（`author_id` 存的是 32 位 hex 主码；`url_token` 会被解析成它）")
    return str(resolved.src_id), (
        f"{REPORT_PREFIX} --author {wanted!r} 是 {resolved.src_id} 的 url_token"
        f"（已解析成主码再过滤）")


def _relational_cell(value) -> tuple[str, bool]:
    """一格 → `(文本, 是否发生了转义)`。

    换行必须转义：真库 `answer.body_text` **62/84 条多行**、最多 **181** 个换行，于是
    `--limit 50` 的"50 条记录"曾经是 **1245 行文本**（spec §2.2 的实测），任何按行解析的
    下游都会把一条记录读成 25 条。`\\r\\n` / `\\n` ⇒ `⏎`、`\\t` ⇒ `⇥`。
    """
    if value is _MISSING:
        return MISSING_CELL, False
    if value is None:
        return "—", False
    text = str(value)
    if not text.strip():
        return "—", False
    escaped = False
    if "\r" in text or "\n" in text:
        text = text.replace("\r\n", "\u23ce").replace("\n", "\u23ce").replace("\r", "\u23ce")
        escaped = True
    if "\t" in text:
        text = text.replace("\t", "\u21e5")
        escaped = True
    return text, escaped


def _relational_joins(specs, kinds) -> list[tuple[str, str, str]]:
    """`--join` 的两种写法 → `join.execute_join` 的 `[(要并入的表, 对端列, 本表列)]`。

    * `--join user:src_id:author_id`（与 `relational --join` 的**同一套**三段式，
      直接复用 `_parse_joins`：`表:对端列:本表列`）；
    * `--join answer:author_id=user:src_id`（`本表:本列=对端表:对端列`，
      **这是 `mm-relational` 的推荐写法**：它把"从哪一列连到哪一列"写成了一次等式）。

    基表只能是这次查询的第一个 kind（`execute_join` 的 `base` 是**一张**表）；
    `--kind` 多值 + `--join` ⇒ 3，理由写在消息里。
    """
    specs = [str(spec) for spec in (specs or [])]
    if not specs:
        return []
    if len(kinds) != 1:
        raise UsageError(
            f"`--join` 只支持**一个**基表（--kind 给的是 {' / '.join(kinds)}）："
            "宽表的 `base` 是一张表，多 kind 的连接要先说清'从哪一类出发'")
    base = kinds[0]
    joins: list[tuple[str, str, str]] = []
    for spec in specs:
        text = spec.strip()
        if "=" in text:
            left, _, right = text.partition("=")
            own_table, _, own_col = left.partition(":")
            other_table, _, other_col = right.partition(":")
            pieces = [own_table.strip(), own_col.strip(),
                      other_table.strip(), other_col.strip()]
            if not all(pieces):
                raise UsageError(
                    f"--join 的等式写法要写成 `本表:本列=对端表:对端列`，收到 {spec!r}")
            if pieces[0] != base:
                raise UsageError(
                    f"--join 里的本表是 `{pieces[0]}`，而这次查询的基表是 `{base}`："
                    "宽表只能从基表出发（`execute_join(base=…)` 是一张表）")
            # `execute_join` 的元组是 `(要并入的表, 对端列, 本表列)`，其中"对端列"是**基表**
            # 那一侧的列、"本表列"是**被并入的那张表**那一侧的列
            # （`join._tables_of` 逐字这么判：`own_col` 必须在 `table` 里）。所以
            # `answer:author_id=user:src_id` ⇒ `("user", "author_id", "src_id")`。
            joins.append((pieces[2], pieces[1], pieces[3]))
        else:
            joins.extend(_parse_joins([text]))
    return joins


def _relational_order(order_values, kinds, columns, *, what: str, outer=()):
    """`--order` → `[(限定列名, 是否降序)]`；不给 ⇒ 空表（渲染层再用缺省 `src_id`）。

    `-` 前缀 = 降序（`--order=-voteup` 必须写成等号形式，argparse 的既有形状）。
    列名的规范化走 `_resolve_column`（同一个规则，不另开一套）；
    `voteup` 是**既有旗标的别名**（`--order voteup` 从 `mm-relational` 第一天就有），
    它在这里被翻成真列名 `voteup_count`——别名表只有这一处。
    """
    raw: list[str] = []
    for value in order_values or []:
        raw.extend(str(value).split(","))
    keys: list[tuple[str, bool]] = []
    for item in raw:
        text = item.strip()
        if not text:
            continue
        descending = text.startswith("-")
        name = text[1:] if descending else text
        name = _ORDER_ALIASES.get(name, name)
        column = _resolve_column(name, kinds, columns, what=what, outer=outer)
        keys.append((column, descending))
    return keys


def _projection(kinds, columns, selected, order_keys, *, keep_sort_keys: bool,
                source_columns=None):
    """投影 → `(标签列表, 取值方式列表)`。

    取值方式两种：`("row", 列名)`（这一行的 kind 自己的列）与 `("fixed", 标签)`
    （只在写明了 `kind.列` 的那一类行上有值，别的 kind 写 `∅`）。

    ## 缺省投影为什么**不带** `kind.` 前缀

    spec §3.4 规则 1 要求列名一律 `kind.column`。缺省值是一个**刻意的例外**，
    理由可判：缺省投影是**面向人的两列**（编号 + 摘要），`--json` 的 `columns` 也照这
    两列暴露；把缺省表头改成 `answer.src_id` 会改掉这个对外的列名，而"我要一份带
    限定名的表"该由 `--select` 表达。所以：

    * 不给 `--select` ⇒ 沿用旧的两列（`src_id` + 这个 kind 的摘要列）；
    * 给了 `--select` ⇒ 列名一律 `kind.列`（一个形状，不许两种）。

    `--order` 的键**只在用户写了 `--select` 或开了 `--json` 时**追加到投影末尾：
    那两条是"我要一份可核验的表"，而"按一个看不见的列排序"正是 spec §2.9 ② 那条缺陷。
    缺省两列那条路不追加——理由同上（旧表头是网页与既有用例的契约）。
    """
    if selected:
        labels = list(selected)
        lookups = [("fixed", label) for label in labels]
        if keep_sort_keys:
            for column, _descending in order_keys:
                if column not in labels:
                    labels.append(column)
                    lookups.append(("fixed", column))
        return labels, lookups
    if source_columns is not None:
        # `--from` 的缺省投影 = **制品的列**（不含恒在的 `src_id` 之外的身份列）。
        # 旧的两列（`src_id` + 摘要）是**库里那条路**的契约（网页按表头定位），
        # 而制品没有"摘要列"这回事——照旧两列会把制品自己的列丢掉，下游再 `--into`
        # 就只剩编号（A-2 的"分组能回灌"正是从这一步开始断的）。
        names = ["src_id"] + [column for column in source_columns if column != "src_id"]
        labels = list(names)
        lookups = [("row", name) for name in names]
        for column, _descending in order_keys:
            if column.split(".")[-1] not in labels:
                labels.append(column)
                lookups.append(("fixed", column))
        return labels, lookups
    if len(kinds) == 1:
        labels = ["src_id"]
        lookups = [("row", "src_id")]
        summary = _relational_summary_column(columns[kinds[0]])
        if summary is not None:
            labels.append(summary)
            lookups.append(("row", summary))
        return labels, lookups
    return (["kind", "src_id", "summary"],
            [("kind", None), ("row", "src_id"), ("summary", None)])


#: "这个 kind 没有这一列"的**哨兵**（渲染成 `∅`），与"这一格是 NULL"（渲染成 `—`）分开。
#: 两者混成一个值，`skipped.missing_column` 就数不出东西，而"缺列"与"空值"在跨类查询里
#: 恰恰是两件不同的事（spec §3.4 规则 2）。
_MISSING = object()


def _projection_cell(record, lookup, columns):
    """按取值方式从一条记录里取一格（缺列 ⇒ `_MISSING`，NULL ⇒ `None`）。"""
    mode, column = lookup
    if mode == "kind":
        return record["kind"]
    if mode == "summary":
        summary = _relational_summary_column(columns[record["kind"]])
        if summary is None:
            return _MISSING
        return record["values"].get(f"{record['kind']}.{summary}", _MISSING)
    if mode == "row":
        return record["values"].get(f"{record['kind']}.{column}", _MISSING)
    return record["values"].get(column, _MISSING)


def _leaves(node):
    """谓词树的叶子（`Compare` / `Between` / `InSet`）——只读遍历，不改树。"""
    if isinstance(node, (And, Or)):
        for part in node.parts:
            yield from _leaves(part)
        return
    if isinstance(node, Not):
        yield from _leaves(node.child)
        return
    yield node


def _looks_numeric(text: str) -> bool:
    import re

    return re.fullmatch(r"-?\d+(?:\.\d+)?", text.strip()) is not None


def _check_literal_family(node, kind, *, where_text: str) -> None:
    """字面量的**类型族**与该列声明的类型冲突 ⇒ 3（spec §6.3 的查询层那一半）。

    ## 为什么必须在编译期拦

    `scan_index(…, '100')` 曾经**静默返回 0 行**（01 §2.7）；引擎侧现在会抛，但它只在
    "结果为空且端点看着像数字"时抛。查询层更早一步：`voteup_count > '100'` 这种写法在
    执行器里会撞上 `int > str`（`executor._matches` 的 `TypeError` 那一支），退出码是
    **1**——而它其实是**写法错误**（3），消息也该说"去掉引号"。两档分开，
    用户才知道该改哪一边。

    类型真值只问 `relational.schema`（`join._declared_type` / `affinity_of` 的那一套）：
    关系侧**没有声明**这一列时**跳过检查**——不猜一个类型（猜错方向的检查会把一条好
    条件拒掉，`join._check_affinity` 的 docstring 为这件事写过一整段）。
    """
    from sentidb.relational import join as relational_join

    for leaf in _leaves(node):
        if isinstance(leaf, Contains):
            # 字面检索（T-03）：`contains` 的右端**永远是文本**（子串匹配），
            # 不存在"数字列配字符串字面量"那一类冲突可判——按文本比是它的本义。
            continue
        column = leaf.field.split(".")[-1]
        try:
            affinity = relational_join.affinity_of(kind, column)
        except ValueError:
            continue
        if isinstance(leaf, Between):
            values = [value for value in (leaf.low, leaf.high) if value is not None]
        elif isinstance(leaf, InSet):
            # **M3 的回归**：加 `Contains` 时给 `_check_literal_family` 加了分支，却漏了
            # `InSet` —— 它没有 `.value`（值域是 `.values`），于是**所有集合查询**都在
            # 编译期抛 AttributeError。集合是谓词语言的核心节点，这条是阻塞级。
            # 空集 `values == ()` ⇒ 循环不跑（`InSet.evaluate` 对空集返回 False =
            # **谁也不匹配**，不是"不过滤"；那条语义在 `predicate.InSet` 的 docstring 里）。
            values = list(leaf.values)
        else:
            values = [leaf.value]
        for value in values:
            if affinity in ("INTEGER", "REAL", "NUMERIC") and isinstance(value, str) \
                    and _looks_numeric(value):
                raise UsageError(
                    f"--where 里的 {column} 是**数字列**，而字面量 {value!r} 是字符串："
                    f"去掉引号写成 {value}（字符串比较会给出'错了但不报错'的答案："
                    f"`11 > '100'` 在字符串序里是 True）。原文：{where_text}")
            if affinity == "TEXT" and isinstance(value, (int, float)) \
                    and not isinstance(value, bool):
                raise UsageError(
                    f"--where 里的 {column} 是**文本列**，而字面量 {value!r} 是数字："
                    f"加引号写成 '{value}'（类型不同时相等判断恒为假，"
                    f"而那会静默返回 0 行）。原文：{where_text}")


def _relational_default_order(store, kind: str) -> bool:
    """主键索引序与默认排序序在这个库的 `kind` 上**逐条**一致吗（快路的唯一判据）。

    ## 两条序各自是什么

    * 默认序（`_relational_sort_rows`，`order_keys` 为空）：`(kind, _order_value(src_id))`；
    * 索引序（`multimodel._idx_key`）：`(kind, _sort_key(值), str(值))`。

    它们**不是同一个公式**：`_sort_key` 对 text 原样、对 int 加位数前缀（`9 → 0019`），
    而 `_order_value` 对**纯数字串**按 `int` 比、其余按字符串比。所以只要库里有一个
    `"0"*32` 的 user id（`identity` 文档明说这是合法的 `CHAR(32)`）、一个前导零的
    bigint 串、或者数字型与 hex 型在同一个 kind 里混着，两条序就会分岔——而分岔的表现
    是**顺序不对但不报错**，正是本轮最不许犯的错。

    ## 为什么判「实测」而不是「按 kind 声明」

    `_ID_SPACE` 只说 id 该是什么形态，管不住行段里**已经躺着**的值（索引是派生的，
    可能由旧数据重建填充）。这里沿主键索引的叶子链**只读键**（不 `_row_at`、不动
    `row_reads`），要求这个序**严格递增**：

    * 严格递增 + `src_id` 唯一 ⇒ 索引序是这个排序键下的**唯一**序，前 N 条必然相同；
    * 任何一处不递增（含相等：同一 `src_id` 的墓碑旧项会让排序键相等）
      ⇒ `False`，调用方整条命令退回全表扫 + 稳定排序。**判不了就当判不了**，不猜；
    * 空索引 ⇒ `False`（活行 0 的 kind 由调用方先跳过，不会走到这一句）。

    ## 为什么不再逐条构造 `EntityKey`（2026-11-21 改）

    原来每条键都 `EntityKey(kind, 键文本)` 再 `_order_value(str(...))`：那要付
    `EntityKey` 的归一校验 + `_order_value` 的 `isascii/isalnum/isdigit` + `int()`，
    实测 **≈3 μs/条**。1× 规模（12.6 万条）是 0.35 s，可以接受；但**放大 100× 就是
    827 万条 ≈ 25 s**，会把 `--limit 10` 的 O(1) 快路整个废掉——那正是这条快路存在的
    意义。所以这里改成**直接在键文本上判**，用两条等价关系绕开对象构造：

    * 纯数字串的**数值序** ≡ `(去掉前导零后的长度, 去零后的文本)` 的字典序
      （位数多的更大；同位数按文本比 ⇔ 按数值比）——不需要 `int()`；
    * 非数字串（hex 主码就是这一类）两条路都按**文本**比 —— 不需要任何归一。

    前提是"整棵树只有一类键"，所以先扫一遍记下出现过哪几类；**两类混着**就说明
    默认序的 `(0,int)` 在前、索引序按 `_sort_key` 摆，两者不再可比 ⇒ 退回
    `_relational_default_order_exact()`（原来那份实现，逐条构造 `EntityKey`）。
    那条路只在"键里混着纯数字与非数字"的脏库上走，本机两个库都没有这种键。
    """
    # 这个判据只依赖「这个库的这份索引 + 这个 kind」，所以结论可以按
    # `(store_id, head, 代码摘要, kind)` 存成派生值：`head` 一变索引必然重建 ⇒ 键就变了。
    # 命中时是 **O(1)**（web 上一屏列好几个 kind 时，这一笔从 5–350 ms 变成读一个小文件）。
    # 对不上/读不出来一律重算（`derived_cache` 的红线），pytest 里它整个关掉。
    cached = derived_cache.load_value(store, "rel-order", {"kind": kind})
    if isinstance(cached, bool):
        return cached
    verdict = _relational_default_order_scan(store, kind)
    derived_cache.save_value(store, "rel-order", {"kind": kind}, verdict)
    return verdict


def _relational_default_order_scan(store, kind: str) -> bool:
    """真正去扫索引的那一趟（上面那个函数负责缓存与判据文档，这一层只管算）。

    前提是"整棵树只有一类键"，所以先扫一遍记下出现过哪几类；**两类混着**就说明
    默认序的 `(0,int)` 在前、索引序按 `_sort_key` 摆，两者不再可比 ⇒ 退回
    `_relational_default_order_exact()`（原来那份实现，逐条构造 `EntityKey`）。
    那条路只在"键里混着纯数字与非数字"的脏库上走，本机两个库都没有这种键。
    """
    from sentidb.identity import _ID_SPACE, _Kind

    try:
        space = _ID_SPACE.get(_Kind(kind))
    except ValueError:
        return False
    if space not in ("bigint", "hex"):
        return False                    # 复合键（follow）没有这一列的主键索引意义

    seen = digits = texts = False
    previous_number = previous_text = None
    exact = False
    try:
        for index_key in store.iter_index_keys(kind, "src_id"):
            if index_key[0] != kind:
                return False            # 一棵树里混了别的 kind：不猜，退回全表
            seen = True
            text = index_key[2]
            if type(text) is not str or not text:
                return False            # 不合这个 kind 的 id 空间：派生结构的垃圾
            if text.isascii() and text.isdigit():
                digits = True
                stripped = text.lstrip("0") or "0"
                current = (len(stripped), stripped)
                if previous_number is not None and not previous_number < current:
                    return False
                previous_number = current
            else:
                texts = True
                if previous_text is not None and not previous_text < text:
                    return False
                previous_text = text
            if digits and texts:
                exact = True            # 两类混着：这一趟的判据不再可比
                break
    except (ValueError, AttributeError):
        # 索引里有一条**不合这个 kind id 空间**的旧项：它是派生结构的垃圾，不是判据。
        # 退回全表（行段才是事实来源）；在这里抛出去等于让一条只读命令死在一个旧索引项上。
        return False
    if exact:
        return _relational_default_order_exact(store, kind)
    return seen


def _relational_default_order_exact(store, kind: str) -> bool:
    """逐条构造 `EntityKey` 的那一版判据（只在"键里混着纯数字与非数字"时才走）。

    保留它是因为那种库上**只有这条路是对的**：默认序按 `(0, int)` 把数字排在前面，
    索引序按 `_sort_key` 摆，两条序可能分岔，而"分岔"的表现是顺序不对却不报错。
    慢（≈3 μs/条）但只在脏库上跑，代价可接受。
    """
    from sentidb.identity import EntityKey

    seen = False
    previous = None
    try:
        for index_key in store.iter_index_keys(kind, "src_id"):
            if index_key[0] != kind:
                return False
            seen = True
            current = _order_value(str(EntityKey(kind, index_key[2]).src_id))
            if previous is not None and not previous < current:
                return False
            previous = current
    except (ValueError, AttributeError):
        return False
    return seen


def _relational_fast_scan_limit(options, node, window, joins, order_keys,
                                source_result) -> int | None:
    """这一条查询能不能走「主键索引前 `offset+limit` 行」的快路；能 ⇒ 返回那个数。

    ## 触发条件（少一条都不走：宁可慢，也不改答案）

    * **一个过滤条件都没有**：`--where` / `--author` / `--min-voteup`（三个都折进
      `node`）、`--since` / `--until`（`window`）、`--join`、`--from`（`source_result`
      换了行源）、`--among` / `--event` / `--random` / `--defect`（取数**之后**的键集/
      行集过滤）；
    * **不给 `--workspace`**：它同样作用在取数之后（`_relational_workspace_filter`），
      先截前 N 行再过滤会少行——这类"先截断再筛"的错不会报错，只会静默少行；
    * **不给 `SIMILAR`**：取数之后打分、没有向量的行会被丢掉；
    * **`--order` 是默认的 `src_id`（ASC）**：`order_keys` 为空，或恰好是
      `[("…src_id", False)]`。别的键、降序都要真排序，索引序帮不上；
    * **`--limit > 0`**：`--limit 0` 是「只数不列」，本来就不需要行，老路照旧
      （这一轮不碰它，它的读数也就不必重新证明）。

    返回值是 `offset + limit`：要取的是前 `offset+limit` **行**，不是本页条数。
    offset 仍然由 `_relational_paginate` 在**全局序**上切，这里不逐 kind 切：
    多 kind 时全局序是 kind 优先，某个 kind 的前 offset 条可能仍落在本页里
    （`--kind answer user --offset 5` 而 answer 只有 3 行，就是现场）。
    """
    if source_result is not None:
        return None
    if node is not None or joins:
        return None
    if window[0] is not None or window[1] is not None:
        return None
    if options["limit"] <= 0:
        return None
    if options.get("workspace") is not None:
        return None
    if options.get("similar") is not None:
        return None
    if options.get("among") is not None or options.get("event") is not None:
        return None
    if options.get("random") is not None:
        return None
    if options.get("defects"):
        return None
    if len(order_keys) > 1:
        return None
    for column, descending in order_keys:
        if descending or str(column).rsplit(".", 1)[-1] != "src_id":
            return None
    return options["offset"] + options["limit"]


def _relational_fetch(store, kinds, columns, node, window, joins, *,
                      fast_limit: int | None = None):
    """逐 kind 取数 → `(records, readings, full_total)`。

    ## 四条规矩

    1. **空 kind 不物化**：`live_rows(kind) == 0` 时**不**取数 —— `all_rows` 会走
       `_rows_of` 把行段**懒建**出来，那会给一条只读命令留下 0 字节的副作用
       （`mm-info` 的 R3 就是这个问题；A26 那条用例钉着 `mm-relational` 这一格）。
    2. **快路（本轮加的）**：`fast_limit` 不是 `None`、且**每一个非空 kind** 都过
       `_relational_default_order` 时，逐 kind 走
       `scan_index(kind, "src_id", None, None, limit=fast_limit)`——只取索引序的前
       `offset+limit` 行，**不再物化整表**。只要有一个 kind 判不了（索引缺失 / 两条序
       不逐条一致），**整条命令**退回老路：多 kind 下一半快一半慢还要各自证明 `total`
       的口径，不值得，也更容易在某天悄悄错。
    3. **没有快路时**：一个 kind 一次 `executor.execute`（主码等值快路径、区间索引、
       全表扫都在它里面），本层没有另一条取数路。
    4. **读数**：`live` 与 `matched` **恒为全库口径**（这一种形状下 = `live_rows`）。
       `scanned` 在老路上是引擎计数器（`store.row_reads` 的差值）；快路上它报的是
       `rows_in(kind)`——也就是老路**会**付出的那个数。为什么快路还要报它：`#! 取数：
       row_reads=…（…:scan）` 是命令输出的一部分（`--json` 的 `readings` 里也在），
       改一个数就改掉了整个输出契约。**真实**的取数次数只记在 `store.row_reads` 上
       （`mm-profile` / trace 读的是它），这里不编第二个计数器。
    """
    from sentidb.relational import executor as relational_executor
    from sentidb.relational import join as relational_join

    records: list[dict] = []
    readings = {"scanned": 0, "per_kind": {}, "index": None}
    # 先逐 kind 数活行：快路的判据要按 kind 判（空 kind 不必证明序），而 `live` 本来
    # 就是每一轮的第一件事。顺序仍是 `kinds` 的顺序，`per_kind` 的键序因此不变。
    live_of = {kind: int(store.live_rows(kind)) for kind in kinds}
    fast = (fast_limit is not None
            and all(live == 0 or _relational_default_order(store, kind)
                    for kind, live in live_of.items()))
    full_total = sum(live_of.values()) if fast else None
    for kind in kinds:
        live = live_of[kind]
        entry = {"live": live, "matched": 0, "scanned": 0}
        readings["per_kind"][kind] = entry
        # **有条件、关系表不在 ⇒ 退 3**（不是退 1，也不是静默不套条件）。
        #
        # 位置在这一行（`live == 0` 的跳过**之前**）：条件能不能表达与"这个 kind 现在
        # 有几行"无关——排在后面的话，同一个 `--kind follow --where …` 在空表上退 0
        # （"没有行"），有行时退 3（"条件用不了"），同一个写法两种意思。
        #
        # 码为什么是 3：`executor.execute` 也会拒，但它是 `ValueError`（码 1，与
        # "库打不开"同一档）；而"这条命令在这个 kind 上表达不了这个条件"是**用法错误**
        # （重试无用、要去改命令）。文案只说人话：能用条件的是哪几个 kind、现在能怎么
        # 拿到这批行。
        if (node is not None or window[0] is not None) \
                and kind not in relational_executor.RELATIONAL_TABLES:
            unplannable = [name for name in kinds
                           if name not in relational_executor.RELATIONAL_TABLES]
            raise UsageError(
                f"`--where` / `--since` 不能用在 {kind} 上：它在关系侧没有对应的表"
                f"（`identity._Kind` 那七个名字里只有 `follow` 是边、没有关系投影），"
                f"条件没法下推（本次的 {' / '.join(unplannable)} 都是这种）。"
                f"**能用条件的是**：{' / '.join(relational_executor.RELATIONAL_TABLES)}。\n"
                f"要按条件筛 {kind}：① `mm-agg --kind {kind} --where …`（条件在内存里"
                f"逐行判，不需要关系表）；② 不要条件，直接 "
                f"`mm-relational --kind {kind} --limit N`（全表扫）。\n"
                f"**不给一份没套条件的行**：那会让调用方把'条件没生效'读成'这些就是全部'。")
        if live == 0:
            continue
        parts = []
        if node is not None:
            parts.append(_rewrite_fields(node, kind))
        if window[0] is not None:
            parts.append(_window_node(f"{kind}.created_at", window[0], window[1]))
        if not parts:
            node_kind = None
        elif len(parts) == 1:
            node_kind = parts[0]
        else:
            node_kind = And(tuple(parts))
        if node_kind is not None:
            _check_literal_family(node_kind, kind, where_text=node_kind.to_text())
        if fast:
            # **只看索引序的前 `offset+limit` 行**：`scan_index` 攒够就停，后面的叶子
            # 页一个都不读。`offset` 不在这里切（见 `_relational_fast_scan_limit`），
            # 仍由 `_relational_paginate` 在合并后的全序上切。
            pairs = store.scan_index(kind, "src_id", None, None, limit=fast_limit)
            readings["index"] = readings["index"] or f"{kind}:scan"
            for key, row in pairs:
                src_id = str(key.src_id)
                values = {f"{kind}.{name}": value for name, value in row.items()}
                records.append({"kind": kind, "src_id": src_id, "values": values})
            entry["matched"] = live
            # 与老路**同一个数**：`all_rows` 会为行段里的每一行（含墓碑）各花一次
            # `_row_at`，所以老路的 `scanned` 恰好是 `rows_in(kind)`。快路没有这些
            # 取数动作，但这个数必须照报（理由见本函数 docstring 第 4 条）。
            entry["scanned"] = store.rows_in(kind)
            readings["scanned"] += entry["scanned"]
            continue
        before = store.row_reads
        if joins:
            result = relational_join.execute_join(
                store, base=kind, joins=joins, where=node_kind, selectivity_of=None)
            rows = [dict(raw) for raw in result]
            for row in rows:
                values = {str(name): value for name, value in row.items()}
                records.append({"kind": kind,
                                "src_id": str(values.get(f"{kind}.src_id")),
                                "values": values})
            readings["index"] = f"join:{kind}+{'/'.join(t for t, _d, _s in joins)}"
        elif node_kind is None:
            # **没有条件、又不走快路 ⇒ 全表扫**（`executor.execute` 的"没有可用的索引
            # 区间"那一档走的也正是这条），所以这里直接用它，不必再喂一个恒真谓词给执行器。
            pairs = store.all_rows(kind)
            rows = [(str(key.src_id), row) for key, row in pairs]
            readings["index"] = readings["index"] or f"{kind}:scan"
            for src_id, row in rows:
                values = {f"{kind}.{name}": value for name, value in row.items()}
                records.append({"kind": kind, "src_id": src_id, "values": values})
        else:
            result = relational_executor.execute(store, node_kind, table=kind)
            rows = [(str(row.get("src_id")), row) for row in result]
            if readings["index"] is None:
                choice = getattr(result, "choice", None)
                label = getattr(result, "action", "scan")
                if choice is not None and getattr(choice, "index", None):
                    label = f"index {choice.index}"
                readings["index"] = f"{kind}:{label}"
            for src_id, row in rows:
                values = {f"{kind}.{name}": value for name, value in row.items()}
                records.append({"kind": kind, "src_id": src_id, "values": values})
        entry["matched"] = len(rows)
        entry["scanned"] = store.row_reads - before
        readings["scanned"] += entry["scanned"]
    return records, readings, full_total


def _random_sample(records: list, count: int, seed) -> tuple[list, int]:
    """**均匀随机取 `count` 条**（N-07），返回 `(这一批, 实际用的种子)`。

    ## 口径（三条）

    1. **先筛、再抽、再排**：`--where` / `--workspace` / `--from` / 时间窗全部先跑完，
       随机只决定"从结果集里取哪几条"；`--order` 只决定**这几条的显示顺序**。
    2. **可复现**：种子给了就用它，没给用 `DEFAULT_RANDOM_SEED`。同一个库、同一组参数、
       同一个种子 ⇒ 两次跑**逐行相同**。"随机"问的是"取哪几条"，不是"每次都不一样"
       ——后者会让"我看到了 3 条可疑的"无法复述。
    3. **与 `--limit` 无关**：`--random 50 --limit 10` = 随机取 **50** 条、再显示前 10。

    `count >= len(records)` ⇒ 全给（不报错：库里就这么多）。抽样之后用**同一个** RNG
    洗一遍顺序：没有 `--order` 时输出顺序也是随机的（否则"随机 50 条"打出来仍按主码排，
    看不出随机过）。
    """
    used = DEFAULT_RANDOM_SEED if seed is None else int(seed)
    if count >= len(records):
        return list(records), used
    rng = random.Random(used)
    picked = rng.sample(range(len(records)), count)
    sample = [records[index] for index in picked]
    rng.shuffle(sample)
    return sample, used


def _relational_sort_rows(records, order_keys):
    """多键排序 + **强制 tie-break**（spec §3.4）。

    `order_keys` 是 `[(限定列名, 是否降序)]`，先写的优先。tie-break 一律追加
    `kind + src_id`：真库 `voteup_count` 有 **9 个取值并列、26 行**，不写 tie-break 时
    "前 20 名"在并列处没有定义，两次分页可以切在同分行的两侧。

    实现是**多趟稳定排序**（从最低优先的键排到最高优先）：`sorted` 是稳定的，所以这一串
    结果等价于"按 keys 依次比较、最后比 tie-break"，不必自己写比较器。
    """
    ordered = sorted(records,
                     key=lambda item: (item["kind"], _order_value(item["src_id"])))
    for column, descending in reversed(order_keys):
        ordered = sorted(ordered,
                         key=lambda item: _order_value(item["values"].get(column)),
                         reverse=descending)
    return ordered


def _index_end_row(store, kind: str, entries, *, forward: bool):
    """从一个结束端往里找**第一条活行**的行（一端都没有活行 ⇒ `None`）。

    为什么不能直接拿 `entries[0]["row"]`：索引项可以指向墓碑行（同一身份换值时旧项要等到
    下一次写才清，删除也先只下掉"当前那一版"的项），而 `all_rows` 给的是活行。两条路的
    口径必须一样，所以这里按 `scan_index` 同一条判据（`_row_at` 对墓碑行返回空、
    `get_row` 对墓碑返回 `None`）把死项跳过去。
    """
    from sentidb.identity import EntityKey

    for index_key, _row_id in (entries if forward else reversed(entries)):
        row = store.get_row(EntityKey(kind, index_key[2]))
        if row is not None:
            return row
    return None


def _created_at_ends(store, kind: str):
    """`created_at` 的 `(最早, 最晚)` 秒数——**只读索引的两端**，不解析整表。

    ## 为什么两端就是最值

    `created_at` 在 `question` / `answer` 上**声明了索引**，而索引键是
    `(kind, 值的保序形式, src_id)`、整棵树按它升序 ⇒ 最小值的行是正向第一条活行，最大值
    的行是反向第一条活行。`_sort_key` 给非负整数写的是 `f"{位数:03d}{数字}"`（"先比位数再
    比数字"），所以**整数族**的键序就是数值序——这是"两端即最值"的地基。

    ## 返回三态（调用方据此决定要不要退回整表扫）

    * `(early, late)`：两端读得懂，且下面那两句核对也过了；
    * `(None, None)`：这一列在索引里一条都没有——空表，或整列都是 null（`None` 不进索引）；
    * `None`：**这条路不适用**，调用方按原来的 `all_rows` 整表扫。

    ## 什么时候宁可退回整表扫

    跨度是印给人看的一句话，**不许**因为省一次扫描而给出一个看着对的错跨度：

    * 这个 kind 没声明 `created_at` 索引，或索引文件不在（索引是派生结构，删掉之后答案不变）；
    * 索引是空的而整表还有活行——说明索引没盖住每一行，两端不可信；
    * 两端的 `created_at` 不是整数（文本族）：文本键序是字典序，`"999"` 排在 `"1000"`
      之后，两端**不是**数值两端；
    * 核对失败：`[0, early)` 或 `[late+1, ∞)` 里还有行 ⇒ 索引与行段对不上。

    最后那两句核对为什么值得付：它们是**两条几乎必然为空的索引区间扫**（一次叶子下行、
    读到第一页就返回），换来的是"两端不是猜的"。它们还顺手兜住了一个已知的理论缺口——
    同一列**混着**整数与数字文本时，两族的键在树里交错，数值序不再等于键序；那种库会被
    核对或"两端不是整数"挡回整表扫。
    """
    from sentidb.mmcmd import events as _mm_events

    if "created_at" not in store.indexed_columns(kind):
        return None
    index = store._index_if_present(kind, "created_at")
    if index is None:
        return None
    # 整棵索引的条目（只有键与行号，**不读行**）。`(kind,)` 是这棵树里的下界：
    # 元组比较在"前缀相同、更短者更小"这一条上，`(kind,)` 比任何 `(kind, 值, id)` 都小。
    entries = index.range((kind,), None)
    if not entries:
        return (None, None) if int(store.live_rows(kind)) == 0 else None
    first = _index_end_row(store, kind, entries, forward=True)
    last = _index_end_row(store, kind, entries, forward=False)
    if first is None or last is None:
        return (None, None)
    early_value = first.get("created_at")
    late_value = last.get("created_at")
    if not (isinstance(early_value, int) and not isinstance(early_value, bool)
            and isinstance(late_value, int) and not isinstance(late_value, bool)):
        return None
    seconds, ok = _mm_events._timestamp_of(early_value)
    if not ok or seconds is None:            # 整数族不该走到这里；走到了就不猜
        return None
    try:
        below = store.scan_index(kind, "created_at", 0, early_value)
        above = store.scan_index(kind, "created_at", late_value + 1, None)
    except ValueError:
        return None
    if below or above:
        return None
    return (float(early_value), float(late_value))


def _relational_span(store, kinds) -> str:
    """这些 kind 的 `created_at` 跨度（`最早 .. 最晚`）。只在**空结果**那条路上算。

    有索引的 kind 只读索引的两端（`_created_at_ends`），没有声明的才退回整表扫。这条输出
    只是给"窗口内 0 行"那句加一个主语，可它原来是**整表解析**：真库 `answer` 8410 行 ×
    9.8 KB 只为印出两个日期。逐 kind 的最值合成与旧实现逐条相同（`min` / `max` 与合并的
    顺序无关，缺 `created_at` 的行两边都跳过）。
    """
    from sentidb.mmcmd import events as _mm_events

    early: float | None = None
    late: float | None = None
    for kind in kinds:
        ends = _created_at_ends(store, kind)
        if ends is not None:
            kind_early, kind_late = ends
        else:
            kind_early = kind_late = None
            for _key, row in store.all_rows(kind):
                seconds, ok = _mm_events._timestamp_of(row.get("created_at"))
                if not ok or seconds is None:
                    continue
                kind_early = seconds if kind_early is None else min(kind_early, seconds)
                kind_late = seconds if kind_late is None else max(kind_late, seconds)
        if kind_early is not None:
            early = kind_early if early is None else min(early, kind_early)
        if kind_late is not None:
            late = kind_late if late is None else max(late, kind_late)
    if early is None or late is None:
        return "（没有可读的 created_at）"
    return (f"{_fmt_time(early)[:10]}..{_fmt_time(late)[:10]}"
            f"（最早 {_fmt_time(early)}、最晚 {_fmt_time(late)}）")


def _relational_empty_note(store, kinds, columns, node, window, options, readings, total):
    """空结果时**把三种空态分开**（spec §3.6）。

    | 情形 | 怎么认 |
    |---|---|
    | 这一类在这个库里没有行 | `live_rows(kind) == 0` |
    | 窗口内没有行 | 只看窗口再数一遍 == 0，而全库 > 0 |
    | 谓词筛掉了全部 | 只看窗口数出来 > 0，加上谓词之后是 0 |

    两条"再数一遍"的代价只在**结果为空**时付一次；它换来的是"0 条"这句话有了主语。
    今天两条命令的输出逐字节相同（spec §2 §Q2 的实测）——那正是这一段要去掉的东西。
    """
    from sentidb.relational import executor as relational_executor

    empties = [kind for kind in kinds if readings["per_kind"][kind]["live"] == 0]
    if len(empties) == len(kinds):
        have = " / ".join(f"{kind} {int(store.live_rows(kind))}" for kind in store.kinds())
        return (f"{REPORT_PREFIX} kind={' / '.join(kinds)} 在这个库里 0 行"
                f"（这个库有的是：{have}）")
    if window[0] is None:
        return None
    in_window: dict[str, int] = {}
    for kind in kinds:
        if readings["per_kind"][kind]["live"] == 0:
            in_window[kind] = 0
            continue
        only_window = _window_node(f"{kind}.created_at", window[0], window[1])
        in_window[kind] = len(relational_executor.execute(store, only_window, table=kind))
    hits = sum(in_window.values())
    window_text = f"{options['since'] or '（不限）'}..{options['until'] or '（不限）'}"
    if hits == 0:
        live_text = " / ".join(
            f"{kind} {readings['per_kind'][kind]['live']}" for kind in kinds)
        return (f"{REPORT_PREFIX} 窗口 {window_text} 内 {' / '.join(kinds)} 0 行；"
                f"全库 {live_text} 行，时间跨度 {_relational_span(store, kinds)}")
    reason = "谓词" if node is not None else "额外的过滤"
    return (f"{REPORT_PREFIX} 窗口内 {hits} 行，{reason} 筛掉 {hits - total} 行"
            f"（过滤后 {total} 行）")


def _relational_render(options, kinds, columns, readings, labels, page, escaped, window,
                       empty_note) -> int:
    """渲染：`--json` 一份、表一份。**列名与行同源**（同一个 `labels`）。"""
    if options["json"]:
        rows = []
        for record in page:
            rows.append([
                MISSING_CELL if value is _MISSING else
                (None if value is None else str(value))
                for value in (_projection_cell(record, lookup, columns)
                              for lookup in options["lookups"])])
        payload = {
            "query": {
                "kinds": list(kinds),
                "where": options["where"],
                "since": options["since"],
                "until": options["until"],
                "select": list(options["selected"]),
                "order": [[column, "desc" if descending else "asc"]
                          for column, descending in options["order_keys"]],
                "limit": options["limit"],
                "offset": options["offset"],
            },
            "window": window,
            "columns": list(labels),
            "rows": rows,
            "readings": readings,
            "store": options["store"],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return EXIT_OK

    table = [[_relational_cell(_projection_cell(record, lookup, columns))[0]
              for lookup in options["lookups"]] for record in page]
    for line in _table(list(labels), table):
        print(line)
    if labels == ["src_id"] and _relational_summary_column(columns[kinds[0]]) is None:
        print(f"# `{kinds[0]}` 没有可展示的文本列（它的列：{' / '.join(columns[kinds[0]])}）")
    for line in _relational_note_lines(options, kinds, readings, labels, escaped, window):
        print(line)
    if empty_note is not None:
        print(empty_note)
    return EXIT_OK


def _relational_note_lines(options, kinds, readings, labels, escaped, window) -> list[str]:
    """说明行（一律 `#!`）。**没有一句是估的**：每个数都来自这一次调用自己的计数器。"""
    lines = []
    query = [f"kind={' / '.join(kinds)}"]
    if options["since"] is not None or options["until"] is not None:
        query.append(f"since={options['since'] or '（不限）'}")
        query.append(f"until={options['until'] or '（不限）'}")
        query.append("Asia/Shanghai 自然日、含首含尾")
    if options["where"] is not None:
        query.append(f"where={options['where']}")
    if options.get("from_text"):
        query.append(options["from_text"])
    if options.get("among_text"):
        query.append(f"among={options['among_text']}")
    if options.get("event_text"):
        query.append(f"event={options['event_text']}")
    for extra in ("author", "min_voteup"):
        if options.get(extra) is not None:
            query.append(f"{extra}={options[extra]}")
    if options["joins"]:
        base = kinds[0]
        query.append("join=" + "、".join(
            f"{base}.{other} = {table}.{own}"
            for table, other, own in options["joins"]))
    lines.append(f"{REPORT_PREFIX} 查询：{'；'.join(query)}")
    denominator = " → ".join(
        f"{kind} 活行 {readings['per_kind'][kind]['live']}"
        f" → 匹配 {readings['per_kind'][kind]['matched']}" for kind in kinds)
    lines.append(f"{REPORT_PREFIX} 分母：{denominator} → 合计 {readings['total']}"
                 f" → 本页 {readings['returned']}")
    order_keys = options["order_keys"] or [("src_id", False)]
    lines.append(f"{REPORT_PREFIX} 排序：" + "，".join(
        f"{column} {'DESC' if descending else 'ASC'}" for column, descending in order_keys)
        + "，kind/src_id ASC（tie-break）")
    lines.append(f"{REPORT_PREFIX} 取数：row_reads={readings['scanned']}"
                 f"（{readings['index'] or '无'}）")
    if window is not None:
        lines.append(f"{REPORT_PREFIX} 时间：{_fmt_time(window['from'])} .. "
                     f"{_fmt_time(window['to'])}（[lo, hi)，含首含尾）")
    lines.append(f"{REPORT_PREFIX} 转义：{escaped} 个单元格含换行/制表符，已转义为 ⏎ / ⇥")
    if options.get("author_note"):
        lines.append(options["author_note"])
    return lines

def _artifact_rows(records, columns, lookups):
    """本页的行 → 制品的行 + **列序**。

    名字去 `kind.` 前缀（`--select` 的标签是限定名，制品里要的是裸列名），
    `kind` / `src_id` 是身份列、不进 `columns`（它们恒在，见 `result.IDENTITY_COLUMNS`）。
    `_MISSING`（这个 kind 没有这一列）**不写**——列序是全体的并集，缺的那一格到写盘时
    铺成 `null`（`result._ordered_row` 的理由：`mm-repro --check` 要求每行键集相同）。
    """
    order: list[str] = []
    rows: list[dict] = []
    for record in records:
        kind = record["kind"]
        row = {"kind": kind, "src_id": str(record["src_id"])}
        for lookup in lookups:
            mode, column = lookup
            if mode == "kind":
                continue
            if mode == "summary":
                name = _relational_summary_column(columns[kind])
                if name is None:
                    continue
                value = record["values"].get(f"{kind}.{name}", _MISSING)
            else:
                name = str(column).split(".")[-1]
                value = _projection_cell(record, lookup, columns)
            if not name or name in ("kind", "src_id"):
                continue
            if name not in order:
                order.append(name)
            if value is not _MISSING:
                row[name] = value
        rows.append(row)
    return rows, tuple(order)


def _records_from_result(store, result, kinds, *, where_node, where_text):
    """制品的行 → 关系面/折叠面的行源形状（`[{"kind","src_id","values"}]`）。

    `--from` 的语义是**换成行源**，不是加一个过滤条件：这批行就是这一次的全部行；
    `--where` 仍然作用在它上面（与库里那条路同一个谓词解释器），但**先查列**——
    制品里没有那一列就不许悄悄按"全不匹配"处理（那会把 0 行说成"筛出来的 0 行"）。
    """
    from sentidb import result as result_module

    wanted = set(kinds)
    records = result_module.to_records(result, kinds=wanted)
    readings = {"scanned": 0, "index": f"result:{result.name}", "per_kind": {}}
    for kind in kinds:
        matched = sum(1 for record in records if record["kind"] == kind)
        readings["per_kind"][kind] = {"live": int(store.live_rows(kind)),
                                      "matched": matched, "scanned": 0}
    if where_node is not None:
        present = set(result.columns) | set(result.synthetic) | {"kind", "src_id"}
        wanted_columns = []
        for part in _leaves(where_node):
            field = str(getattr(part, "field", ""))
            wanted_columns.append(field.split(".")[-1])
        absent = sorted({name for name in wanted_columns if name not in present})
        if absent:
            raise UsageError(
                f"`--where` 里的这些列不在这份制品里：{'、'.join(absent)}"
                f"（制品 {result.name} 的列：{' / '.join(sorted(present - {'kind', 'src_id'}))}）"
                "—— 制品是快照，它没有的列就是没有；**不会**把它当成『全不匹配』")
        kept = []
        for record in records:
            row = {name.split(".", 1)[-1]: value
                   for name, value in record["values"].items()}
            if _relational_matches(row, where_node, record["kind"]):
                kept.append(record)
        records = kept
    return records, readings, where_text


def _relational_matches(row, node, kind):
    """在**制品的一行**上求值（`relational.executor._matches` 的唯一调用点）。

    谓词的列名先按这一类改写（`_rewrite_fields`：裸列名 → `kind.列`），再交给执行器
    那一个求值器——**不在这里写第二份比较逻辑**。
    """
    from sentidb.relational import executor as relational_executor

    return relational_executor._matches(row, _rewrite_fields(node, kind))


def _write_artifact(args, store, options, kinds, columns, page, *, total):
    """`--into NAME`：把**这一页**写成制品。**不带 `--into` ⇒ 立刻返回 `None`、一个字节都不碰。**"""
    name = getattr(args, "into", None)
    if name is None:
        return None
    from sentidb import result as result_module

    rows, names = _artifact_rows(page, columns, options["lookups"])
    # `--from` 一条路：制品的列可能**不是** schema 里的声明列（分组表、换身份产物）。
    # 声明列照旧进 `columns`；其余进**这一份制品自己的** `synthetic`——否则第二次
    # `--into`（A-2 的 `top → five`）会被列契约退 5。
    if options.get("source_result") is not None:
        declared = {column for kind in kinds for column in store.columns_of(kind)}
        write_columns = tuple(name for name in names if name in declared)
        write_synthetic = tuple(name for name in names if name not in declared)
    else:
        write_columns = names
        write_synthetic = ()
    order_keys = options["order_keys"] or [("src_id", False)]
    argv = {"kinds": list(kinds)}
    for key in ("where", "since", "until", "author", "min_voteup"):
        if options.get(key) is not None:
            argv[key] = options[key]
    if options.get("selected"):
        argv["select"] = list(options["selected"])
    argv["order"] = [[column, bool(descending)] for column, descending in order_keys]
    argv["limit"] = int(options["limit"])
    argv["offset"] = int(options["offset"])
    statement = getattr(args, "statement", None)
    return result_module.write_result(
        store, command="mm-relational", name=str(name), origin="rows",
        rows=rows, columns=write_columns, synthetic=write_synthetic, argv=argv,
        statement=statement if isinstance(statement, str) else None,
        limit=int(options["limit"]), offset=int(options["offset"]), total=int(total),
        force=bool(getattr(args, "force", False)),
        pin=options.get("workspace_pin"))


def _pinned_records(store, view, kinds, members, columns, node, window):
    """**按区的键集 + 锚那一版**造出候选行，返回 `(records, readings)`（D-02 的关系侧）。

    与 `_relational_fetch` 的三点不同，都是"取景"逼出来的：

    1. **候选是区的成员键**（每区 1000 key 硬上限），不是"全库扫"——所以不用执行器、
       也不做谓词下推，代价是 `O(区在这一类里的键数)` 次点查；
    2. 每个键只读一次 `view.get_row(key)`：读的就是锚那一版的字节（不是当前版）；
    3. `--where` / `--author` / `--min-voteup` / `--since` / `--until` 全部**在取景之后**
       在内存里判（`executor._matches`，与下推那份是同一份谓词语义）。
       代价：**索引下推用不上**——换来的是"筛出来的每一条，显示的值真的满足条件"。
       不做下推还有一层必要：下推会漏掉"当前版不匹配、锚版匹配"的行（例如 `voteup`
       777 → 5，`--where voteup_count > 100` 在锚版上该命中）。

    在锚那一版里**还不存在**的键（`get_row` 为 `None`）**跳过**：它当时确实不在库里。
    """
    from sentidb.identity import EntityKey
    from sentidb.relational import executor as relational_executor

    by_kind = {kind: 0 for kind in kinds}
    records: list[dict] = []
    for kind in kinds:
        names = columns[kind]
        parts = []
        if node is not None:
            parts.append(_rewrite_fields(node, kind))
        if window[0] is not None:
            parts.append(_window_node(f"{kind}.created_at", window[0], window[1]))
        if not parts:
            node_kind = None
        elif len(parts) == 1:
            node_kind = parts[0]
        else:
            node_kind = And(tuple(parts))
        for member_kind, src_id in sorted(members):
            if member_kind != kind:
                continue
            row = view.get_row(EntityKey(kind, src_id))
            if row is None:
                continue
            if node_kind is not None and not relational_executor._matches(row, node_kind):
                continue
            records.append({"kind": kind, "src_id": str(src_id),
                            "values": {f"{kind}.{name}": row.get(name) for name in names}})
            by_kind[kind] += 1
    readings = {"scanned": 0, "index": None,
                "per_kind": {kind: {"live": int(store.live_rows(kind)),
                                    "matched": by_kind[kind], "scanned": 0}
                             for kind in kinds}}
    return records, readings


def _relational_columns(store, options):
    """kind 校验 + 列集（`--from` 的列就是制品的列）+ 连接解析；`options["joins"]` 换成解析后的。"""
    available = store.kinds()
    requested = list(options["kinds"])
    if not requested:
        raise UsageError("要给一个 `--kind`（这个库有的是哪些，见 `mm-info`）")
    for kind in requested:
        if kind not in available:
            raise UsageError(
                f"这个库没有 `{kind}` 这一类（有的是：{' / '.join(available)}）")
    kinds = [kind for kind in available if kind in set(requested)]
    source_result = options.get("source_result")
    if source_result is not None:
        # `--from`：**行源的列就是制品的列**（D-01：`Result.columns` 是权威列序）。
        # 不这么做的话 `--order=-count` / `--select src_id,count` 会拿**库里**的列集去校验，
        # 而分组表/换身份产物的列本来就不在 schema.json 里——那会把一条合法链路判成 3。
        artifact_columns = tuple(dict.fromkeys(("src_id", *source_result.columns,
                                                *source_result.synthetic)))
        columns = {kind: artifact_columns for kind in kinds}
    else:
        columns = _columns_per_kind(store, kinds)
    joins = _relational_joins(options["joins"], kinds)
    outer = tuple(dict.fromkeys(table for table, _dst, _src in joins))
    options["joins"] = joins          # 说明行印的是**解析后**的那一份（不是用户原文）
    return kinds, columns, joins, outer, source_result


def _relational_projection_plan(options, kinds, columns, outer):
    """`--select` / `--order` 归一，外加 `SIMILAR` 对投影与缺省排序的影响。"""
    selected: list[str] = []
    for name in options["selected"]:
        qualified = _resolve_column(name, kinds, columns, what="--select", outer=outer)
        if qualified not in selected:
            selected.append(qualified)
    order_keys = _relational_order(options["order"], kinds, columns, what="--order",
                                   outer=outer)
    # `SIMILAR "…"`（T-04 / M3②）：它是**关系管道里的一次打分**，`score` 是合成列
    # （库里没有这一列，所以**不过** `_resolve_column`：那一关会当场拒掉它）。
    # 给了 SIMILAR 就一定把 `score` 投出来——"结果带 score"是这条子句的产物，
    # 不是可选装饰；缺省排序也跟着换成"最像的在前"。
    similar_text = options.get("similar")
    if similar_text is not None:
        if not selected:
            selected.append(_resolve_column("src_id", kinds, columns, what="--select",
                                            outer=outer))
        if "score" not in selected:
            selected.append("score")
        if not order_keys:
            order_keys = [("score", True)]
            options["order_text"] = "score"       # 说明行要跟着说"按什么排的"
    return selected, order_keys, similar_text


def _relational_key_filters(records, options):
    """两个**键集约束**（`--among` / `--event`）：都只筛行、不换行源，可叠。"""
    # `--among`：**键集约束**（不是行源）。空集 ⇒ 0 行，**不是**"不过滤"。
    among = options.get("among")
    if among is not None:
        keys = among["keys"]
        via = among["via"]
        before = len(records)
        if via is None:
            records = [record for record in records
                       if str(record["src_id"]) in keys]
        else:
            records = [record for record in records
                       if str(record["values"].get(f"{record['kind']}.{via}")) in keys]
        options["among_text"] = (f"{among['name']}（{len(keys)} 个键；按 {via or '主码'} 对）"
                                 f" → 留下 {len(records)} / {before}")

    # `--event`（T-12）：与 `--workspace` 同一个形状（**键集约束**），两个一起给就是
    # **取交**——"这个事件在区里的那部分"是常用问法，而两个都是键集，取交没有任何歧义。
    # 与 `--among` 同样可以叠（都是键集）。
    event_scope = options.get("event")
    if event_scope is not None:
        before = len(records)
        event_members = event_scope["members"]
        records = [record for record in records
                   if (str(record["kind"]), str(record["src_id"])) in event_members]
        options["event_text"] = (
            f"{event_scope['event_id']}（{len(event_members)} 条成员）"
            f" → 留下 {len(records)} / {before}")
    return records


def _relational_workspace_filter(records, members, pinned_now, view, store, pin):
    """`--workspace` 的成员集过滤；取景没生效（`--join` / `--from`）时明说。"""
    if members is not None and not pinned_now:
        records = [record for record in records
                   if (record["kind"], record["src_id"]) in members]
        if view is not None:
            # 取景**没生效**（`--join` / `--from` 的行源不是版本化的）：明说，不假装。
            print(f"# ⚠ 取景没有生效：这条查询的行源不是版本化的（`--join` / `--from`），"
                  f"正文读的是当前版（区锚的观测时间是 {_fmt_pinned_at(store, pin)}）")
    return records


def _relational_similar_scores(store, records, similar_text):
    """`SIMILAR`：给**这批结果行**打一次向量分；没有向量的行丢掉（不按 0 分算）。"""
    if similar_text is not None:
        # T-04：给**这批结果行**打一次向量分（`vector_top_k(keys=…)` 正是那个口：
        # 候选池被限定在这里，不重扫全库、也不改别的取值）。
        # 没有向量的行**丢掉**（打不了分），不按 0 分算——0 分是一个名次，而它不是。
        from sentidb.identity import EntityKey as _EntityKey

        wanted = {_EntityKey(record["kind"], record["src_id"]) for record in records}
        scores: dict[tuple[str, str], float] = {}
        dropped = 0
        if wanted:
            hits, _seen = store.vector_top_k(text=similar_text, keys=wanted,
                                             k=len(wanted))
            scores = {(key.kind, str(key.src_id)): score for score, key, _row in hits}
        scored: list[dict] = []
        for record in records:
            score = scores.get((record["kind"], record["src_id"]))
            if score is None:
                dropped += 1
                continue
            record["values"]["score"] = score        # 合成列：与 `selected` 里的 `score` 对上
            scored.append(record)
        records = scored
        if dropped:
            print(f"# SIMILAR：{dropped} 条没有向量、打不了分，**没有列进结果**"
                  "（不按 0 分算：0 分是一个名次，而它不是）", file=sys.stderr)
    return records


def _relational_defect_filter(store, records, options):
    """`--defect` 的行条件（判据与 `mm-info` 同一份 `defect_sets`）。"""
    defect_specs = options.get("defects") or []
    if defect_specs:
        # N-05：**行条件**。判据只来自 `defects.defect_sets`（`mm-info` 那一行读的是同一个
        # 函数）⇒ "仪表盘那个数"与"点进去的行数"必然相等。
        from sentidb import defects as _defects

        index = _defects.defect_sets(store)
        for spec in defect_specs:
            code, _sep, column = str(spec).partition(":")
            if code not in _defects.CODES:
                raise UsageError(
                    f"--defect 只有 {' / '.join(_defects.CODES)}"
                    "（逐列另可写 `dangling:<kind>.<column>`）：收到 "
                    f"{spec!r}")
            if column:
                if code != "dangling":
                    raise UsageError(
                        f"`{code}:{column}` 这种逐列写法只对 dangling 有意义"
                        "（另外两类是按行/按键定义的）：收到 " + repr(spec))
                pieces = column.split(".")
                wanted = (index["dangling_by_column"].get((pieces[0], pieces[1]))
                          if len(pieces) == 2 else None)
                if wanted is None:
                    known = sorted(kind + "." + col
                                   for kind, col in index["dangling_by_column"])
                    raise UsageError(
                        f"外键声明里没有 {column!r}（声明过的：{' / '.join(known) or '（无）'}）")
            else:
                wanted = index[code]
            records = [record for record in records
                       if (record["kind"], record["src_id"]) in wanted]
        counts_text = (f"无向量 {len(index['no_vector'])} / 悬空 {len(index['dangling'])}"
                       f"（按行）/ 多版本 {len(index['multi_version'])}")
        detail = _defects.dangling_columns(index)
        if detail:
            counts_text += "；其中 " + " / ".join(f"{name} {count}" for name, count in detail)
        options["defect_note"] = f"缺陷：{counts_text}；本次筛的是 {' + '.join(defect_specs)}"
    return records


def _relational_paginate(records, options, readings, order_keys, *,
                         full_total: int | None = None):
    """抽样 → 排序 → 分页，并把读数写进 `readings`；返回 `(page, total, matched_total)`。

    `full_total` 是「**全库匹配行数**」的一个外部答案（主键快路：那一趟只取了
    `offset+limit` 条，`len(records)` 只是这一页的原料，**不是分母**）。docstring 的
    「截断之后分页的分母是假的」同一条：不许拿扫到的条数当 `total`。
    `None` = 老路，`total` / `matched_total` 仍然等于 `len(records)`（一字不改）。
    """
    matched_total = len(records) if full_total is None else int(full_total)
    sample_n = options.get("random")
    if sample_n is not None:
        records, used_seed = _random_sample(records, sample_n, options.get("random_seed"))
        options["random_note"] = (
            f"随机抽样：从 {matched_total} 条里取 {len(records)} 条（seed={used_seed}）；"
            "随机只决定**取哪几条**，`--order` 只决定显示顺序")
    total = matched_total if full_total is not None else len(records)
    ordered = _relational_sort_rows(records, order_keys)
    page = ordered[options["offset"]:options["offset"] + options["limit"]]
    readings["total"] = matched_total
    readings["matched"] = matched_total
    if sample_n is not None:
        readings["sampled"] = total
    readings["returned"] = len(page)
    readings["limit"] = options["limit"]
    readings["offset"] = options["offset"]
    readings["skipped"] = {"no_time": 0, "bad_time": 0, "missing_column": 0}
    return page, total, matched_total


def _relational_execute(store, args, options) -> int:
    """旗标形态与语句形态**共用的那一条**：归一 → 取数 → 投影 → 排序 → 分页 → 渲染。

    两处条件源在这里汇成**一个**中间表示（`options`），所以"同一条查询两种写法"不会各
    算各的——这也是 `mm-query` 与 `mm-relational --statement` 逐字节相同的地基。
    """
    kinds, columns, joins, outer, source_result = _relational_columns(store, options)
    selected, order_keys, similar_text = _relational_projection_plan(
        options, kinds, columns, outer)
    node = None
    if options["where"] is not None:
        node = _where_node(options["where"], kinds, columns,
                           check_columns=source_result is None)
    extra = []
    options["author_note"] = None
    if options["author"] is not None:
        value, options["author_note"] = _author_value(store, kinds[0], options["author"])
        extra.append(Compare(f"{kinds[0]}.author_id", "=", value))
    if options["min_voteup"] is not None:
        extra.append(Compare(f"{kinds[0]}.voteup_count", ">=", int(options["min_voteup"])))
    if extra:
        node = extra[0] if node is None else And(tuple([node, *extra]))
        _check_where_columns(node, kinds, columns,
                             where_text="--author / --min-voteup", what="过滤")

    from sentidb.mmcmd import events as _mm_events

    lo, hi = _mm_events._day_bounds(options["since"], options["until"])
    window = (None, None) if (options["since"] is None and options["until"] is None) \
        else (lo, hi)

    labels, lookups = _projection(kinds, columns, selected, order_keys,
                                  keep_sort_keys=bool(selected) or options["json"],
                                  source_columns=(None if source_result is None
                                                  else columns[kinds[0]]))
    options["lookups"] = lookups
    options["selected"] = selected
    options["order_keys"] = order_keys

    # `--workspace` **只在给了的时候**生效（不给 = 全库，不套 current_workspace）。
    # 它必须**早于取数**：区锚（`corpus_seq`）决定"怎么取数"（D-02 的关系侧取景）。
    ws_id, members, pin = None, None, None
    if options["workspace"] is not None:
        ws_id, members, pin = _mm_workspace_view(args)
    view = _pin_view(store, pin) if members is not None else None
    pinned_now = view is not None and source_result is None and not joins
    # B-07：`--into` 要记下**这批行是按哪一版读出来的**（按区取景时是区的锚，不是当前 head）。
    options["workspace_pin"] = int(pin) if (pinned_now and pin) else None

    fast_limit = _relational_fast_scan_limit(options, node, window, joins, order_keys,
                                            source_result)
    # 只有库里那条取数路可能走快路；另外两条（区取景 / 制品）恒为 None（= 老口径）。
    full_total = None
    if pinned_now:
        # D-02：候选 = **区的键集**（≤ 每区 1000 key），逐键点查锚那一版 ⇒ 再 `--where`
        # ⇒ 再排序 ⇒ 再分页。"筛的、排的都是你看到的那一版"（见 `_pinned_records`）。
        records, readings = _pinned_records(store, view, kinds, members, columns,
                                           node, window)
        readings["index"] = f"workspace（观测 {_fmt_pinned_at(store, pin)}）"
    elif source_result is not None:
        # `--from`：**行源换成制品**。`scanned` 记 0（这一趟一行都没从库里扫），
        # 读数里的 `per_kind[kind]["live"]` 仍是**库里**的活行数（分母与库无关的那一半）。
        records, readings, _where_text = _records_from_result(
            store, source_result, kinds, where_node=node, where_text=options["where"])
    else:
        records, readings, full_total = _relational_fetch(
            store, kinds, columns, node, window, joins, fast_limit=fast_limit)

    records = _relational_key_filters(records, options)
    records = _relational_workspace_filter(records, members, pinned_now,
                                           view, store, pin)
    records = _relational_similar_scores(store, records, similar_text)
    records = _relational_defect_filter(store, records, options)
    page, total, matched_total = _relational_paginate(records, options, readings,
                                                      order_keys,
                                                      full_total=full_total)

    empty_note = None
    if total == 0:
        empty_note = _relational_empty_note(store, kinds, columns, node, window,
                                           options, readings, total)
    escaped = 0
    missing = 0
    for record in page:
        for lookup in lookups:
            value = _projection_cell(record, lookup, columns)
            if value is _MISSING:
                missing += 1
            _text, changed = _relational_cell(value)
            escaped += 1 if changed else 0
    readings["skipped"]["missing_column"] = missing

    # `--into`（D-01 的制品口）：**排在渲染之前**——`--json` 会短路渲染，而写盘不该被短路。
    # ⚠️ 不给 `--into` 时它立刻返回 None：下面每一行输出都不受影响。
    artifact = _write_artifact(args, store, options, kinds, columns, page, total=total)

    code = _relational_render(options, kinds, columns, readings, labels, page, escaped,
                              None if not (options["since"] or options["until"])
                              else _window_readings(*window), empty_note)
    if not options["json"]:
        scope = "全库" if members is None else (
            f"工作区 {ws_id}（观测 {_fmt_pinned_at(store, pin)}）" if pinned_now
            else f"工作区 {ws_id}")
        print(f"# {scope}：匹配 {matched_total} 条，本页 {len(page)} 条"
              f"（--limit {options['limit']}、--offset {options['offset']}"
              f"、--order {options['order_text']}；`--limit 0` = 只数不列）")
        if options.get("defect_note"):
            print(f"# {options['defect_note']}")
        if options.get("random_note"):
            print(f"# {options['random_note']}")
        if artifact is not None:
            print(f"# 制品：{artifact}（{len(page)} 行；写的就是本页）")
    elif artifact is not None:
        # `--json` 的 stdout 只能有 JSON（`json.loads` 必须整体可解析）⇒ 提示走 stderr。
        print(f"# 制品：{artifact}（{len(page)} 行；写的就是本页）", file=sys.stderr)
    return code


def _statement_source(args) -> str | None:
    """`--statement` / `--file` → 语句原文（都没有 ⇒ `None`）。两者同时给 ⇒ 3。"""
    statement = getattr(args, "statement", None)
    path = getattr(args, "statement_file", None)
    if isinstance(statement, (list, tuple)):
        # `mm-query` 的位置参数是 `nargs="*"`（不加引号也能写），这里按空格接回去；
        # `mm-relational --statement` 收的是一个字符串。同一个入口两种形状，只在这里归一。
        statement = " ".join(str(item) for item in statement) or None
    if statement is not None and path is not None:
        raise UsageError(
            "`--statement` 与 `--file` **恰好给一个**：两个都给时以谁为准是猜的")
    if path is not None:
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"--file 读不出来：{path}（{exc}）") from None
    return None if statement is None else str(statement)


def _relational_flags_given(args) -> list[str]:
    """`--statement` 的互斥检查：这些旗标与语句是**两个条件源**。"""
    given = []
    for name, option in (("kind", "--kind"), ("id", "--id"), ("author", "--author"),
                         ("min_voteup", "--min-voteup"), ("where", "--where"),
                         ("since", "--since"), ("until", "--until"),
                         ("select", "--select"), ("join", "--join"),
                         ("from_result", "--from"), ("among", "--among"),
                         ("order", "--order")):
        value = getattr(args, name, None)
        if value not in (None, [], ()):
            given.append(option)
    for name, option, default in (("limit", "--limit", 50), ("offset", "--offset", 0)):
        if getattr(args, name, default) != default:
            given.append(option)
    return given


def _run_statement(args, source: str) -> int:
    """`mm-relational --statement` 与 `mm-query` 的**同一个入口**（D-95 的第 2 条）。

    判据是"两条命令输出逐字节相同"（plan T10-1）。它成立的**方式**不是两边小心地写成
    一样，而是**只有一个实现**：`mm-query` 的 handler 把语句交给本函数，
    `mm-relational` 的 `--statement` 也交给本函数。两处各留一份编译正是这条判据存在的理由。
    """
    from sentidb import querylang

    statement = querylang.parse_statement(source)
    if statement.wants_vectors():
        return _run_hybrid_statement(args, statement)
    return _run_relational_statement(args, statement)


def _run_hybrid_statement(args, statement) -> int:
    """带向量条件的语句：`mm-hybrid` 那条管道（**今天 `mm-query` 的原文照搬**）。

    一个字节的渲染都没有改：`# 库记录:` / `# 语句:` / 计划行 / `分数\\t编号\\t正文` /
    stderr 的"只给出 N 条"。**旧写法仍按原样工作，靠的就是这一段一个字都没动**。

    **模型的来源**：`mm-query` 有 `--embedding`（缺省 hash）；`mm-relational` 的参数表里
    没有它（`test_a26` 钉着"没有 --embedding"），于是它走"**按库记录的那个模型**"
    （`embedding_from_store`，与 `mm-corpus-*` 同一条"库是权威"的口径）。
    在同一个库上，两条命令因此拿到同一个模型、打出同一行 `# 库记录:`。
    """
    if getattr(args, "embedding", None) is None:
        args.embedding_from_store = True
    store = _open_mm_store(args)
    try:
        ws_id, members, pin = _mm_workspace_view(args)
        if getattr(args, "verify", False):
            report = store.verify()
            print(report)
            if not report.ok:
                return 1
        print(f"# 库记录: embedding={store.embedding_recorded or '未记录（老库）'}")
        print(f"# 语句: {' '.join(statement.source.split())}")
        if statement.explain:
            for line in _mm_plan_lines(statement.run(store)):
                print(line)
            return 0
        result = statement.run(store)
        for line in _mm_plan_lines(result.plan):
            print(line)
        rows = _filter_to_workspace(list(result), members, statement.kind, ws_id)
        # D-02：区钉在 `corpus_seq` 时正文按那一版读（与 `mm-hybrid` 同一份 `_pin_rows`）。
        view = _pin_view(store, pin)
        if view is not None:
            print(f"# 取景：按 {_fmt_pinned_at(store, pin)} 那一版读正文"
                  "（名次与向量仍是当前版的）")
            rows = _pin_rows(store, view, rows, statement.kind)
        for row in rows:
            print(f"{row['score']:.4f}\t{row['src_id']}\t{row.get('body_text', '')}")
        if result.exhausted:
            print(f"# 只给出 {result.returned} 条（要了 {result.k} 条）——"
                  f"库里符合条件的就是这么多", file=sys.stderr)
        return 0
    finally:
        store.close()


def _order_spec_from_statement(item: str) -> str:
    """`ORDER voteup_count DESC` → `-voteup_count`（旗标形态的那一个写法）。

    语句里用 `DESC` / `ASC` 后缀，旗标里用 `-` 前缀：这是同一个意思的两种写法，
    转换只有这一处（`--order` 与 `ORDER` 的列名规范化仍然走 `_relational_order`）。
    """
    text = str(item).strip()
    lowered = text.lower()
    for suffix, sign in ((" desc", "-"), (" asc", "")):
        if lowered.endswith(suffix):
            name = text[:len(text) - len(suffix)].strip()
            if not name:
                raise UsageError(f"ORDER 里的 {item!r} 少了列名")
            return f"{sign}{name}"
    return text


def _run_relational_statement(args, statement) -> int:
    """不带向量条件的语句：折成**与旗标形态同一个中间表示**再执行。

    语句里的子句只是旗标的另一种写法，所以这里当"把语句折成旗标"处理：
    `kinds` / `where` / `select` / `order` / `since` / `until` / `limit` 七项，
    逐项落到 `_relational_execute` 的入参上。渲染层与之共用。
    """
    options = {
        "kinds": list(statement.kinds),
        "where": statement.where,
        "selected": list(statement.select or ()),
        "order": [_order_spec_from_statement(item) for item in (statement.order_by or ())],
        "order_text": "、".join(statement.order_by or ()) or "src_id",
        "since": statement.since,
        "until": statement.until,
        "limit": 0 if statement.explain else statement.limit,
        "offset": 0,
        "json": bool(getattr(args, "json", False)),
        "joins": [],
        "author": None,
        "min_voteup": None,
        "workspace": getattr(args, "workspace", None),
        "store": getattr(args, "store", ""),
        # `SIMILAR "…"`（T-04 / M3②）：语句里的**可选**向量打分。它不改这条命令的身份
        # （仍然一个图条件都没有），只在关系管道里插一次打分。
        "similar": statement.similar,
        # 语句形态没有 `RANDOM n` 子句（N-07 先用旗标；加子句要连带 `_RELATIONAL_KEYWORDS`）。
        "random": None,
        "random_seed": None,
        # 缺陷筛选（N-05）也只有旗标形态：语句里加 `DEFECT …` 子句要连带词法表。
        "defects": [],
    }
    if getattr(args, "embedding", None) is None:
        # `SIMILAR` 要模型：`mm-relational` 的参数表里**没有** `--embedding`
        # （`test_a26` 钉着），所以按**库记录的那个**现建——与 `_run_hybrid_statement`
        # / `mm-corpus-*` 同一条"库是权威"的口径。
        args.embedding_from_store = True
    store = _open_mm_store(args)
    try:
        return _relational_execute(store, args, options)
    finally:
        store.close()


def _relational_cli_check(args: argparse.Namespace):
    """`mm-relational` 旗标形态的参数门（全在开库**之前**判）；返回归一后的 kind 名。"""
    names = _relational_kinds(args.kind)
    if len(names) != 1 and args.id is not None:
        raise UsageError(
            f"`--id` 只对**一个** kind 有意义（--kind 给的是 {' / '.join(names)}）："
            "单条模式问的是'这一类的这个主码长什么样'")
    if args.limit < 0:
        raise UsageError(f"--limit 不能是负数：收到 {args.limit}（`0` = 只数不列）")
    if args.offset < 0:
        raise UsageError(f"--offset 不能是负数：收到 {args.offset}")
    # N-07 随机抽样：`--random` 要正整数（0 是"取 0 条"，那是 `--limit 0` 的事，不是抽样）；
    # `--random-seed` 只在配 `--random` 时有意义——单独给是"以为自己在换样本"的假动作。
    sample_n = getattr(args, "random", None)
    if sample_n is not None and sample_n <= 0:
        raise UsageError(
            f"--random 要正整数：收到 {sample_n}（`--random 0` 不是'不抽样'，是'取 0 条'——"
            "不抽样就别给这个参数）")
    if getattr(args, "random_seed", None) is not None and sample_n is None:
        raise UsageError(
            "--random-seed 只能配 --random：种子只在'随机取哪几条'时有用，"
            "单独给它不会改变任何结果")
    if args.limit > RELATIONAL_MAX_ROWS:
        raise UsageError(
            f"--limit {args.limit} 超过上限 {RELATIONAL_MAX_ROWS}：截断之后分页的分母是假的"
            f"——要么加 `--since/--until` 或 `--where` 把行数压下来，要么分页取")
    if len(names) > RELATIONAL_MAX_KINDS:
        raise UsageError(
            f"--kind 一次最多 {RELATIONAL_MAX_KINDS} 个（= 库的 kind 上限），"
            f"收到 {len(names)} 个")
    if getattr(args, "into", None) is not None:
        if args.id is not None:
            raise UsageError(
                "`--id` 与 `--into` 不能同时给：单条模式打印的是**一行十三列**，"
                "不是一批行。要落成制品请用 `--kind … --where` 取那一行"
                "（判定仍是 0/1/3 那三档）")
        if args.join:
            raise UsageError(
                "`--into` 与 `--join` 这一轮还不能一起给：宽表里来自**对端表**的列不属于"
                "任何一张声明表，而制品的列契约要求每一列都能对上 schema"
                "（对不上就退 5，那比不支持更让人迷惑）。先用不带 `--join` 的投影取键，"
                "导出时再连")

    if args.from_result is not None:
        for option, given in (("--workspace", args.workspace is not None),
                              ("--join", bool(args.join)),
                              ("--since", args.since is not None),
                              ("--until", args.until is not None),
                              ("--event", getattr(args, "event", None) is not None),
                              ("--among", args.among is not None)):
            if given:
                raise UsageError(
                    f"`--from` 与 {option} 不能同时给：`--from` 是**换成行源**"
                    f"（这批行就是这一次的全部行），{option} 是另一种取景/过滤，"
                    "两个叠在一起说不清谁在筛谁。要用条件请写在**写制品**那一步")
    if args.among_via is not None and args.among is None:
        raise UsageError(
            "`--among-via` 只服务 `--among`：没有键集，'哪一列去对'没有意义")

    return names


def _relational_source_and_among(store, args, kinds, columns):
    """`--from` 的行源制品 + `--among` 的键集制品；返回 `(source_result, from_text, among)`。"""
    source_result = None
    from_text = None
    if args.from_result is not None:
        from sentidb import result as result_module

        source_result = result_module.read_result(
            store, args.from_result, allow_stale=bool(args.allow_stale))
        if source_result.origin == "groups":
            raise UsageError(
                f"这份制品是分组表（origin=groups）：它的行是『某一组』，不是库里的实体，"
                f"喂不进关系面。要取行请先 `mm-export --from {source_result.name}` 把它"
                "导出去看，或换一份 origin=rows 的制品")
        from_text = (f"from=制品 {source_result.name}"
                     f"（{len(source_result.rows)} 行；第 {source_result.head} 版）")

    among = None
    if args.among is not None:
        from sentidb import result as result_module

        key_result = result_module.read_result(store, args.among,
                                               allow_stale=bool(args.allow_stale))
        among = {"name": key_result.name,
                 "keys": frozenset(str(src_id) for _kind, src_id in key_result.keys),
                 "via": args.among_via}
        if args.among_via is not None:
            lacking = [name for name in kinds if args.among_via not in columns[name]]
            if lacking:
                raise UsageError(
                    f"`--among-via {args.among_via}`：{' / '.join(lacking)} 没有这一列"
                    f"（{(' / '.join(kinds))} 的列："
                    f"{' / '.join(columns[kinds[0]])}）")
    return source_result, from_text, among


def _relational_options(store, args, kinds, source_result, from_text, among):
    """把旗标归一成 `_relational_execute` 的中间表示（`options`）。"""
    options = {
        "kinds": kinds,
        "where": args.where,
        "selected": _split_column_arguments(args.select, what="--select"),
        "order": list(args.order or []),
        "order_text": "、".join(args.order or []) or "src_id",
        "since": args.since,
        "until": args.until,
        "limit": args.limit,
        "offset": args.offset,
        "json": bool(args.json),
        "joins": list(args.join or []),
        "author": args.author,
        "min_voteup": args.min_voteup,
        "workspace": args.workspace,
        "store": args.store,
        "source_result": source_result,
        "from_text": from_text,
        "among": among,
        # 旗标形态**没有** `SIMILAR`（这条命令的名字就是"不带向量条件"的那一半；
        # `--similar` 不开放）。语句形态那条走 `_run_relational_statement`。
        "similar": None,
        "random": getattr(args, "random", None),
        "random_seed": getattr(args, "random_seed", None),
        "defects": list(getattr(args, "defect", None) or []),
        # `--event`（T-12）：已签字事件的**键集约束**。与 `--from` 互斥（两个都是
        # 行源：一个给"这些行"，一个给"这些键"——叠在一起说不清谁在筛谁）。
        "event": (None if getattr(args, "event", None) is None
                  else _event_scope(store, args.event)),
    }
    return options


def _cmd_mm_relational(args: argparse.Namespace) -> int:
    """`mm-relational`：**不带向量条件**的关系读写面（按主码查 / 列出实体 / 集合查询）。

    ## 为什么它必须是一条**独立命令**（spec §4 第 3 行）

    `mm-query` / `mm-hybrid` 的三个条件**全部必填**（`FIND` + `FOLLOWING` + `SIMILAR` /
    `VECTOR`）——"列出一个人的所有回答""按主码看一个实体长什么样""把总库里的实体列出来
    挑进工作区"这三件事今天**没有任何命令能做**（`mm-history` 只给版本摘要、`mm-info` 只
    数个数）。把必填改成可选就是改**混合查询的定义**，所以另起一条：本命令一个向量都不读
    （唯一例外是 `--statement` 收到一条**带向量条件**的语句——那时它自己就是在要向量，
    详见 `_run_hybrid_statement`）。

    D-95 把它从"两种过滤 + 两列"扩成**一条集合查询**：`--kind` 多值 / `--where` /
    `--since --until` / `--select` / `--join` / `--json`。五个维度全部复用现成实现
    （表见本段顶部那段注释），本命令只做"归一 → 取数 → 投影 → 排序 → 分页 → 渲染"。

    ## 三种拒绝、三种码（本命令最承重的分工）

    | 情形 | 码 | 为什么 |
    |---|---|---|
    | `--kind` 不是这个库的一类 | **3** | 参数错（重试无用），且消息要列出"有的是哪些" |
    | 这个 kind **没有那一列**（`question --author`） | **3** | **静默忽略 = 返回全表当"过滤结果" = 假读数** |
    | `--id` 的**数据不存在**（含只有墓碑） | **1** | **ID 格式没错，是数据没有它**——用 3 会把"去库里找别的"读成"你命令写错了" |

    顺序钉死：**先 kind 合法 → 再列存在 → 再数据存在**（先报 kind 才说得清"可用过滤有哪些"）。

    ## 只列活行、空库不物化

    `store.all_rows(kind)` 已经跳过墓碑（与所有读路径一个口径）；而 `live_rows(kind) == 0`
    时**直接当空**、不去 `all_rows`：后者会走 `_rows_of` 把行段**懒建**出来，那会给一条
    只读命令留下 0 字节的副作用（`mm-info` 的 R3 就是这个问题）。

    ## `--workspace` 只在**给了**的时候生效

    不给 `--workspace` ⇒ **全库**（不套用 `current_workspace`）：`mm-relational` 的语义是
    "看总库"，把 `--select` 存下的当前区悄悄套上来会让"全库有一条、区里没有"这种读数
    分不清是过滤还是数据。给了就与 `mm-query --workspace` **同一套**权限
    （`require_workspace_readable`）与同一份成员集折叠（`workspace_member_keys`）。
    """
    statement = _statement_source(args)
    if statement is not None:
        conflicts = _relational_flags_given(args)
        if conflicts:
            raise UsageError(
                f"`--statement` 与这些旗标**不能同时给**：{' / '.join(conflicts)}"
                "——两个条件源会引出'谁覆盖谁'的第二条规则（spec §8 的 T6）")
        return _run_statement(args, statement)

    names = _relational_cli_check(args)
    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）
    try:
        available = store.kinds()
        for name in names:
            if name not in available:
                raise UsageError(
                    f"这个库没有 `{name}` 这一类（有的是：{' / '.join(available)}）")
        kinds = [kind for kind in available if kind in set(names)]
        if not kinds:
            # S-05：`--defect` / `--event` / `--random` 都允许不给 `--kind`，于是
            # "仪表盘那个数点穿"的默认写法会撞上 `kinds[0]` 的 IndexError（traceback）。
            raise UsageError(
                "要给 `--kind`（或一条带 `FIND` 的语句）："
                f"这个库里可以当成行源的是 {' / '.join(available)}"
                "——不给 kind 时不知道按哪一类去数")
        kind = kinds[0]
        columns = _columns_per_kind(store, kinds)

        source_result, from_text, among = _relational_source_and_among(
            store, args, kinds, columns)

        def require_column(column: str, why: str) -> None:
            """这个 kind **没有**那一列 ⇒ 3（**绝不静默忽略**：那会给出假读数）。"""
            if column in columns[kind]:
                return
            usable = store.indexed_columns(kind)
            listed = "、".join(f"`{name}`" for name in usable) if usable else "无"
            raise UsageError(
                f"`{kind}` 没有 `{column}` 这一列（可用的过滤：{listed}）"
                f"——{why}；本命令**不会**静默忽略它（那会把全表当成过滤结果）。"
                f"它的列：{' / '.join(columns[kind])}")

        if args.author is not None:
            require_column("author_id", "--author 打的是 author_id")
        if args.min_voteup is not None:
            require_column("voteup_count", "--min-voteup 打的是 voteup_count")

        # ---- 单条模式：**数据不存在 ⇒ 1**（不是 3）----
        if args.id is not None:
            from sentidb.identity import EntityKey

            key = EntityKey(kind, args.id)
            row = store.get_row(key)
            if row is None:
                raise ValueError(
                    f"总库里没有 {kind}/{key.src_id}（没有活行：没入库、或已被删成墓碑）")
            for line in _table(list(columns[kind]),
                               [[_audit_cell(row.get(name)) for name in columns[kind]]]):
                print(line)
            print(f"# {kind}/{key.src_id}（单条模式：全部列；墓碑按「没有」处理）")
            return EXIT_OK

        return _relational_execute(
            store, args,
            _relational_options(store, args, kinds, source_result, from_text, among))
    finally:
        store.close()


def _parse_vector_argument(text: str) -> list[float]:
    """`--vector "0.1, 0.2, …"` → 浮点列表。**坏值 ⇒ 3**（参数写法错，不是数据状态错）。

    三个都拒：空段（`"1,,2"`）、非数（`"1,abc"`）、非有限（`nan` / `inf`）。
    最后一个不是吹毛求疵：`nan` 会让 `_cosine` 算出 `nan`，排序变成"谁排前面取决于
    NaN 的比较规则"，而那**不会报错**——一个看起来有结果、实际没有名次的读数。
    """
    parts = [part.strip() for part in str(text).split(",")]
    if not parts or any(not part for part in parts):
        raise UsageError(
            f"--vector 要写成逗号分隔的数字（例如 `0.1, 0.2, 0.3`），收到 {text!r}")
    try:
        values = [float(part) for part in parts]
    except ValueError:
        raise UsageError(
            f"--vector 里有不是数字的段：{text!r}（要写成逗号分隔的数字）") from None
    if any(not math.isfinite(value) for value in values):
        raise UsageError(
            f"--vector 里有 nan / inf：{text!r}（它们没有方向，排序也就没有名次）")
    return values


def _vector_project(args, store, hits, *, fast: bool = False) -> int:
    """`mm-vector --project 2`：把**这次结果的这批向量**投影到二维（T-07）。

    ## 为什么挂在 `mm-vector` 上

    投影的输入是"当前这一批向量"——谁定义这一批，谁就该开这个开关。`mm-vector` 正是那个
    读口（`-k` / `--from` / `--workspace` 都在它上面），另开一条命令会把"哪批向量"再定义
    一次，两条口径迟早漂。

    ## `hits` 里的 `score` 对 `--all` 是 `None`

    `--all` 不按相似度排，所以"这条多像查询"根本不存在（没有查询方向）。投影一个 score
    都不用，但**不编一个 0.0 出来**：这个元组后面还要被别的分支读，假分数会在那里变成
    一个看起来正常的读数。

    ## 三件事写在这里

    * **符号确定**（`projection._fix_sign`）：每个主成分里绝对值最大的分量取正 ⇒ 两次跑
      同号。**没有这条，界面每次刷新点都会左右翻转**，而那种错看起来像"随机"。
    * **样本少/退化不静默**：`n < 2` ⇒ 3；零方差 / 解释方差 < 5% ⇒ 坐标照给 + 一行
      `低可信`（原因与数字都写出来）。
    * **坐标是合成列**：`--into` 落成制品时 `px` / `py` 进 `synthetic`，所以 `--from` 能
      把它读回来——"投影一次、反复画"成立（不必每次重算）。

    ## `fast=True`（`--all` 专用，2026-11-18）

    `--all` 的批量是**作用域内全部活行**（真库上百万级），纯 Python 的协方差是
    `O(n·d²)` 次解释器内循环（1,500 条 × 512 维实测 20.5 s ⇒ 8,386 条约 115 s、
    82,719 条约 32 min）。慢到跑不完时唯一"省时间"的办法就是少投点——那是静默降级，
    所以换成 numpy 后端（同一个 `project_2d`、同一条符号规则、同一条解释方差口径）。
    既有 `--similar / --vector` 那条路一个字节都不变（`fast` 缺省 `False`）。
    """
    from sentidb import projection as projection_module
    from sentidb import result as result_module

    if args.select is not None:
        raise UsageError(
            "`--project` 与 `--select` 不能同时给：投影输出的列就是 `px` / `py`"
            "（再叠一份自定义列序会让「图上那个点」与「表里那一行」对不上）")
    vectors: list[list[float]] = []
    kept = []
    missing = 0
    for score, key, row in hits:
        vector = store.get_vector(key)
        if vector is None:
            missing += 1
            continue
        vectors.append([float(value) for value in vector])
        kept.append((score, key, row))
    if missing:
        # 不静默：这些键在向量投影里"活着"却取不到向量（维度元数据缺失/坏库），
        # 少几个点必须说出来——否则图和库里对不上而没人知道为什么。
        print(f"# ⚠ {missing} 条活向量取不到向量（维度元数据缺失？），已跳过")
    try:
        projected = projection_module.project_2d(vectors, fast=fast)
    except projection_module.ProjectionError as exc:
        raise UsageError(f"投影失败：{exc}") from exc

    rows = []
    rendered = []
    for (score, key, _row), (px, py) in zip(kept, projected["points"]):
        rows.append({"kind": key.kind, "src_id": str(key.src_id),
                     "px": px, "py": py})
        rendered.append([key.kind, str(key.src_id), f"{px:.4f}", f"{py:.4f}"])
    for line in _table(["kind", "src_id", "px", "py"], rendered):
        print(line)
    artifact = None
    if getattr(args, "into", None) is not None:
        artifact = result_module.write_result(
            store, command="mm-vector --project", name=args.into, origin="rows",
            rows=rows, columns=(), synthetic=("px", "py"), argv=sys.argv[1:],
            limit=len(rows), total=len(rows), force=getattr(args, "force", False))
    print(f"# 投影：{len(rows)} 个点 × 2 维（解释方差 "
          f"{projected['explained'][0]:.1%} + {projected['explained'][1]:.1%} = "
          f"{projected['explained'][0] + projected['explained'][1]:.1%}）")
    if projected["low_confidence"]:
        print(f"# ⚠ {projected['low_confidence']}")
    print("# 符号是确定的（每个主成分里绝对值最大的分量取正）：两次跑同号，"
          "界面不会左右翻转")
    _note_artifact(artifact, len(rows))
    return EXIT_OK


class _ExplicitIntAction(argparse.Action):
    """`-k` 的 Action：值照收，同时记下"这个开关**真的**出现在 argv 里"。

    为什么不用"值 != 缺省"来判：`-k 10` 与缺省 `10` 分不开，而 `--all -k 10` 是冲突
    （取前 10 与取全部），静默收下它就是把用户说的那句话改掉。
    """

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "k_given", True)


def _check_vector_all(args) -> None:
    """`mm-vector --all` 的前置判据：**四条冲突全部 ⇒ 3**（2026-11-18）。

    `--all` 只定义一件事——"这批点是**作用域内全部活行**"（受 `--workspace` / `--kind`
    约束），所以：

    1. `--all` + `--similar` ⇒ 3（**两个条件源**：全部 vs 最像这句话的前 k 条）；
    2. `--all` + `--vector` ⇒ 3（同上：`--vector` 也是一个查询方向）；
    3. `--all` 不给 `--project` ⇒ 3（`--all` 只对投影有意义。否则它就是"列全部向量"的
       第二个入口，而 `mm-vector` 的表格形态永远是 top-k）；
    4. `--all` + `-k` ⇒ 3（取前 k 与取全部冲突——`--all` 已经规定了点数）。

    第四条要能看见"`-k 10`"这种**与缺省值相同**的显式写法，所以 `-k` 的 Action 会顺手
    记下 `k_given`（见 `_explicit_int_action`）；比默认值不可靠。
    """
    for name, option, what in (("similar", "--similar", "按文本算查询向量、再取前 k 条"),
                               ("vector", "--vector", "按给定的查询向量取前 k 条")):
        if getattr(args, name, None) is not None:
            raise UsageError(
                f"`--all` 与 `{option}` 不能同时给：`--all`（作用域内**全部**活行）与 "
                f"`{option}`（{what}）是**两个条件源**，叠在一起说不清这批点是「全部」"
                "还是「最像的前 k 条」。要全部：`--all --project 2`；"
                "要前 k 条：去掉 `--all`")
    if getattr(args, "project", None) is None:
        raise UsageError(
            "`--all` 必须与 `--project 2` 一起给：`--all` 只对**投影**有意义"
            "（「作用域内全部活行」投到二维）。不给 `--project` 的 `--all` 等于另开一个"
            "「列全部向量」的入口，而 `mm-vector` 的表格形态是 top-k——那会变成第二条真值")
    if bool(getattr(args, "k_given", False)):
        raise UsageError(
            "`--all` 与 `-k` 不能同时给：取前 k 与取全部冲突"
            "（`--all` 已经把点数定成作用域内全部活行，`-k` 只能改一条不存在的名次）")


def _live_entity_keys(store, kinds) -> set:
    """这些 kind 里**有活行**的身份（一趟 `fold`，**不物化行**）。

    一趟 `fold` 就是一次行号序扫描，墓碑行的跳过规则与 `all_rows` 完全同一条
    （`_row_at` 对墓碑行返回 `{}`），所以"这条向量的实体还在不在"这个判定与
    `vector_top_k` 的 `get_row` 守卫等价——但它**不保留行**：`answer` 一行 9.8 KB，
    82,719 行全物化是几百 MB，而这里只要一个集合。
    """
    found: set = set()
    for kind in sorted(kinds):
        def step(acc, key, row, _found=found):
            _found.add(key)
            return acc
        store.fold(kind, init=None, step=step)
    return found


def _vector_all_hits(store, kind, keys) -> tuple[list, int]:
    """`mm-vector --all` 的候选：作用域内**全部**活行——不排序、不截断、不算相似度。

    ## 候选从 `vector_live_rows()` 来（与 `vector_top_k` **同一个**活行口径）

    死行（被换掉的旧向量、已删实体的向量）不在那张表里 ⇒ 墓碑天然不出现。这里**不做**
    任何按相似度的排序（没有查询方向，排谁都没有意义），只按 `EntityKey` 升序输出——
    **确定性**是输出契约的一部分（同一份库两次跑，点的顺序必须一样）。

    ## 那些 `(None, key, None)` 里的两个 `None`

    * `score=None`：`--all` 没有查询方向，"多像"这件事不存在。**不编一个 0.0**：假分数
      后面会被当成真读数。
    * `row=None`：`--all` 只服务**投影**（`_check_vector_all` 挡掉了不带 `--project` 的
      用法），而投影只读 `key` 与向量。行在真库里是 9.8 KB/行的事实，为一个不读的字段
      把整库物化几百 MB 是白花；"实体还在不在"由 `_live_entity_keys` 那趟 `fold` 回答。

    返回 `(hits, missing)`：`missing` 是"向量活着但实体已删/坏库"的条数，由调用方说出来。
    """
    wanted = sorted(key for key in store.vector_live_rows()
                    if (kind is None or key.kind == kind)
                    and (keys is None or key in keys))
    if not wanted:
        return [], 0
    live = _live_entity_keys(store, {key.kind for key in wanted})
    hits = [(None, key, None) for key in wanted if key in live]
    return hits, len(wanted) - len(hits)


def _vector_check_args(args: argparse.Namespace) -> tuple[bool, object]:
    """`mm-vector` 的参数门：`--all` 的四条冲突 / 来源恰好一个 / `-k` / 向量解析。

    全部在开库**之前**判：它们与库里的数据无关，撞开库只会把话埋进无关的 I/O。
    """
    all_rows = bool(getattr(args, "all_rows", False))
    if all_rows:
        # 先判冲突（四条都 ⇒ 3）：它们与库里的数据无关，撞开库只会把话埋进无关的 I/O。
        _check_vector_all(args)
    elif (args.similar is None) == (args.vector is None):
        raise UsageError(
            "`--similar`（按文本算向量）与 `--vector`（直接给向量）**恰好给一个**："
            "两个都不给就没有查询方向，两个都给时『用哪个』是猜的")
    if args.k < 0:
        raise UsageError(f"-k 不能是负数：收到 {args.k}（`0` = 只数不列）")
    query_vector = None
    if args.vector is not None:
        query_vector = _parse_vector_argument(args.vector)
    if args.similar is not None and args.embedding is None:
        raise UsageError(
            "这条命令要用文本算向量，需要 `--embedding`；或者改用 `--vector` 直接给向量"
            "（`MultiModelStore` 不猜嵌入模型：换一个模型就换一个向量空间，"
            "分数会全变而不报错）")
    if getattr(args, "from_result", None) is not None and args.workspace is not None:
        # C2 第 2 条：两个取景叠在一起说不清谁筛谁。对 `mm-vector` 尤其明显——
        # 制品已经是"这批键"，再套一个区只是在同一个候选池上再筛一遍，
        # 而 top-k 与工作区过滤的先后会改变名次（D-54）。
        raise UsageError(
            "`--from` 与 `--workspace` 不能同时给：制品已经是候选池了，"
            "再叠一个区没有意义（两个取景叠在一起说不清谁筛谁）。"
            "要用区，请先在不带 `--from` 的那一步把范围落成制品，再用 `--from` 读它")
    return all_rows, query_vector


def _vector_scope(store, args):
    """kind 校验 + `--from` 的候选池（制品）；返回 `(keyset, from_text)`。"""
    kinds = store.kinds()
    if args.kind is not None and args.kind not in kinds:
        raise UsageError(
            f"这个库没有 `{args.kind}` 这一类（有的是：{' / '.join(kinds)}）")
    keyset = None
    from_text = None
    if getattr(args, "from_result", None) is not None:
        # `--from`：**候选池换成制品**（不是"再筛一次全库 top-k"）。这一条与
        # `--workspace` 一样是"取景"，但它的候选集是给出的，不再从全库排。
        from sentidb import result as result_module

        source = result_module.read_result(
            store, args.from_result,
            allow_stale=bool(getattr(args, "allow_stale", False)))
        if source.origin == "groups":
            raise UsageError(
                f"这份制品是分组表（origin=groups）：它的行不是库里的实体，"
                "没有向量可排。要用行源请选一份 origin=rows 的制品")
        keyset = {key for key, _row in result_module.to_pairs(source)}
        from_text = f"from=制品 {source.name}（{len(keyset)} 个键）"
    return keyset, from_text


def _vector_hits(store, args, query_vector, keyset, all_rows):
    """取命中：`--all` 是作用域全部活行，否则是全库 top-k（返回 `(hits, total)`）。"""
    if all_rows:
        # `--all`：候选是**作用域内全部活行**（不排名、不截断）。`-k` 已经被挡掉，
        # 所以这里一个截断都不做——少投几个点就是静默降级。
        hits, skipped = _vector_all_hits(store, args.kind, keyset)
        total = len(hits) + skipped
        if skipped:
            print(f"# ⚠ {skipped} 条活向量找不到对应的活行（已删实体 / 墓碑），已跳过")
    else:
        hits, total = store.vector_top_k(text=args.similar, vector=query_vector,
                                         kind=args.kind, k=args.k, keys=keyset)
    return hits, total


def _vector_workspace_filter(store, args, hits, all_rows):
    """`--workspace`：过滤在 top-k **之后**（D-54）+ 区钉那一版换正文。"""
    # `--workspace` **只在给了的时候**生效（与 `mm-relational` 同一口径）。
    ws_id, members, pin = ((None, None, None) if args.workspace is None
                           else _mm_workspace_view(args))
    if members is not None:
        hits = [item for item in hits
                if (item[1].kind, str(item[1].src_id)) in members]
        if all_rows:
            # `--all` 没有 k 名额这回事（D-54 的提示在这里是假的，不能照抄）。
            print(f"# 工作区 {ws_id}：`--all` 直接按成员集取全部，"
                  "没有『区外成员占用 k 名额』这回事")
        else:
            print("⚠️ 区外成员可能占用 k 的名额（D-54）")
        # D-02：区钉在 `corpus_seq` 时正文按那一版读。命中的是 `(score, key, row)`
        # 三元组（`_pin_rows` 收的是行字典），所以这里就地换那一行。
        view = _pin_view(store, pin)
        if view is not None:
            print(f"# 取景：按 {_fmt_pinned_at(store, pin)} 那一版读正文"
                  "（名次与向量仍是当前版的）")
            pinned = []
            for score, key, row in hits:
                at = view.get_row(key)
                if at is None:
                    continue          # 那一版里它还不存在
                pinned.append((score, key, at))
            hits = pinned
    return hits, ws_id, members


def _vector_render(args, store, hits, selection, keyset, from_text, total,
                  ws_id, members) -> int:
    """投影 → 表格 → 制品 → 收尾提示（`--project` 不走这里）。"""
    rendered = []
    for score, key, row in hits:
        summary_column = _relational_summary_column(store.columns_of(key.kind))
        cells = []
        for name in selection:
            if name == "score":
                cells.append(f"{score:.4f}")
            elif name == "kind":
                cells.append(key.kind)
            elif name == "src_id":
                cells.append(str(key.src_id))
            elif name == _SUMMARY:
                cells.append("—" if summary_column is None
                             else _audit_cell(row.get(summary_column)))
            else:
                cells.append(_audit_cell(row.get(name)))
        rendered.append(cells)
    for line in _table(list(selection), rendered):
        print(line)
    artifact = _write_vector_artifact(args, store, hits, selection, kinds=keyset,
                                      from_name=(None if from_text is None
                                                 else args.from_result))
    kind_label = "全部" if args.kind is None else str(args.kind)
    if from_text is None:
        print(f"# 命中 {len(rendered)} 条（-k {args.k}；候选 {total} 条活向量；"
              f"--kind {kind_label}）")
    else:
        print(f"# 命中 {len(rendered)} 条（-k {args.k}；{from_text}；"
              f"--kind {kind_label}）")
    if members is not None:
        print(f"# 工作区 {ws_id}：过滤在 top-k 之后（D-54）——区内成员若不在全库 "
              f"top-{args.k} 里会看不到")
    _note_artifact(artifact, len(rendered))
    return EXIT_OK


def _cmd_mm_vector(args: argparse.Namespace) -> int:
    """`mm-vector`：**纯向量 top-k**（全库最像这句话的 N 条，不需要任何图条件）。

    ## 为什么它必须是一条独立命令（spec §1.1）

    `mm-query` / `mm-hybrid` 的三个条件全部必填——那是**混合查询的定义**，不是缺陷。
    而"全库最像这句话的 10 条回答"今天**没有任何命令能做**（`mm-relational` 一个向量
    都不读，`mm-info` 只数个数）。把必填改成可选就是改混合查询的语义，所以另起一条。

    ## 两条硬规矩

    * **来源恰好一个**：`--similar`（文本，要模型算向量）或 `--vector`（直接给）。
      两个都给时"用哪个"是猜的；都不给时没有查询方向——都 ⇒ **3**；
    * **没有模型却给 `--similar` ⇒ 3**：**绝不**静默降级成 hash。换一个模型就是换一个
      向量空间，分数会全变而**不报错**——那正是最贵的一类假读数。

    ## 只返回活行

    候选来自 `store.vector_top_k`（它从 `vector_live_rows()` 取）⇒ 墓碑与已删实体
    天然不出现；死行复活由 V5 钉住。

    ## `--workspace` 只在**给了**的时候生效，且过滤在 top-k 之后

    不给 `--workspace` ⇒ 全库（**不**套 `current_workspace`：那会让 `--select` 静默
    改掉"全库最像的 10 条"的读数）。给了就与 `mm-query --workspace` 同一套权限与同一份
    成员集折叠；过滤点仍是 top-k 之后（`D-54`）⇒ 区内成员若不在全库 top-k 里会看不到，
    所以输出里**必须**有那行提示——本轮不改取景语义。

    ## `--all`（2026-11-18）：不排相似度，投影**作用域内全部活行**

    区屏「分布」视图要把**每条语料**的语义向量点都画出来（让簇自己浮现）。`--similar`
    只能给出"最像某句话的前 k 条"，所以 `--project` 的批量此前**不可能**是全部作用域。
    `--all` 补的就是这个批量：没有查询方向 ⇒ 不排名、不截断，只受 `--workspace` /
    `--kind` / `--from`（给了的话）约束。

    它**必须**与 `--project` 一起用（否则就是"列全部向量"的第二个入口，见
    `_check_vector_all` 的四条冲突）；**不需要** `--embedding`——一条文本都不编码，
    也就没有"降级成 hash"这回事（那条判据管的是 `--similar`）。
    """
    all_rows, query_vector = _vector_check_args(args)
    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）
    try:
        keyset, from_text = _vector_scope(store, args)
        hits, total = _vector_hits(store, args, query_vector, keyset, all_rows)
        hits, ws_id, members = _vector_workspace_filter(store, args, hits, all_rows)
        selection = _vector_selection(args.select, store)
        if getattr(args, "project", None) is not None:
            if all_rows:
                scope = "全库" if args.kind is None else f"--kind {args.kind}"
                extra = "" if keyset is None else f"，--from 的 {len(keyset)} 个键"
                print(f"# 作用域：全部活行（--all；{scope}{extra}）"
                      "，不按相似度排序、不截断")
            return _vector_project(args, store, hits, fast=all_rows)
        return _vector_render(args, store, hits, selection, keyset, from_text,
                              total, ws_id, members)
    finally:
        store.close()


#: `mm-vector` 的缺省投影里"摘要"那一格的名字（不是库里的列）。
_SUMMARY = "摘要"

#: `mm-vector` 的缺省投影（**逐字节**沿用加 `--select` 之前的四列）。
_VECTOR_DEFAULT = ("score", "kind", "src_id", _SUMMARY)


def _vector_selection(select, store) -> tuple[str, ...]:
    """`--select` → 要渲染的那几列（含 `score` / `kind` / `src_id` / `摘要`）。

    合成列（`score` / `kind` / `src_id`）与声明列都收；不认识的 ⇒ **3 并列出可用的**——
    `mm-vector` 以前把四列写死，`--select` 之后"写错一列"必须比"少一列"响。
    """
    tokens = _split_column_arguments(select, what="--select")
    if not tokens:
        return _VECTOR_DEFAULT
    declared = {column for kind in store.kinds() for column in store.columns_of(kind)}
    allowed = {"score", "kind", "src_id", _SUMMARY} | declared
    unknown = [token for token in tokens if token.split(".")[-1] not in allowed]
    if unknown:
        raise UsageError(
            f"--select 里有认不出的列：{'、'.join(unknown)}"
            f"（可用的：score / kind / src_id / {_SUMMARY} / 声明列如 "
            f"{' / '.join(sorted(declared)[:6])} …）")
    return tuple(token.split(".")[-1] for token in tokens)


def _write_vector_artifact(args, store, hits, selection, *, kinds, from_name):
    """向量结果 → 制品（`score` 是**合成列**，不再靠渲染硬塞第四格）。"""
    name = getattr(args, "into", None)
    if name is None:
        return None
    from sentidb import result as result_module

    declared = tuple(column for column in selection
                     if column not in ("score", "kind", "src_id", _SUMMARY))
    synthetic = ("score",) if "score" in selection else ()
    rows = []
    for score, key, row in hits:
        item = {"kind": key.kind, "src_id": str(key.src_id)}
        for column in declared:
            item[column] = row.get(column)
        if _SUMMARY in selection:
            summary_column = _relational_summary_column(store.columns_of(key.kind))
            if summary_column is not None:
                item[summary_column] = row.get(summary_column)
        if "score" in selection:
            item["score"] = round(float(score), 4)
        rows.append(item)
    columns = list(declared)
    for row in rows:
        for column in row:
            if column not in ("kind", "src_id", "score") and column not in columns:
                columns.append(column)
    return result_module.write_result(
        store, command="mm-vector", name=str(name), origin="rows", rows=rows,
        columns=tuple(columns), synthetic=synthetic,
        argv={"k": int(args.k), "kind": args.kind, "select": list(selection),
              "from": from_name},
        force=bool(getattr(args, "force", False)),
        from_name=from_name)


#: `mm-graph` 的跳数上限（spec §3.2：防爆的硬上限；要更深得先有按需分页/剪枝的设计）。
GRAPH_MAX_DEPTH = 6


#: `_UserTokens` 的**自适应退回**阈值：逐键取数攒够这么多个**不同**的 `src_id`
#:（命中与未命中都算——两种单价一样是 0.2 ms），就一次性把整张 `user` 表读成映射表。
#:
#: 两个实测数（真库 `_scratch/bge_full/mm`，126,323 行 user 表、126,308 个活行）：
#: 整表物化 `all_rows("user")` = **1,179 ms**（逐行解析 payload），单行 `get_row`
#:（主键索引）= **0.2 ms**。于是 4,096 × 0.2 ms ≈ 0.8 s，已经与"一次整表扫描"同量级：
#: 在这之前逐键更省，在这之后继续逐键就是净亏（"输出 10 万个不同用户" ≈ 20 s，
#: 而整表只要 1.18 s）。所以阈值取 4,096，按**不同的键**数而不是调用次数。
USER_TOKEN_LAZY_LIMIT = 4096


class _UserTokens:
    """`user` 的显示名与反查：**按需取数**，不再一上来就把整张 user 表物化。

    ## 为什么不再是一张 dict

    这里原来是 `_user_token_map()`：一个 `{src_id: url_token}` 的整表 dict，代价是
    `store.all_rows("user")` —— 真库 **126,323 行 / 1,179 ms**（一行一行解析 payload）。
    而 `mm-graph --seed X --hops 1` 只用到其中 **2** 行、`mm-hybrid --follower` 只要
    **1** 行，于是整表物化成了那条命令里最大的一笔（实测整条 5,152 ms）。换成两个
    按需动作：

    * `display(key)`：单键走 `get_row`（主键索引，实测 0.2 ms），**逐键记忆化**——
      同一个 `src_id` 只取一次，值仍是 `url_token`、取不到退主码；
    * `resolve(token)`：先按主码 `get_row` 试一次（与原 `_resolve_graph_user` 的
      第一步一字不差），**只有主码不中**才按 `url_token` 找——**先在字节上预筛、
      只解析命中的那几行**（见 `_find_by_url_token`），**不整表建反查表**；同一个
      token 的答案（含「确实没有」）按 token 记忆化，只扫一遍。

    ## 自适应退回（`USER_TOKEN_LAZY_LIMIT`）

    真要打印上万个**不同**用户时，逐键 `get_row` 会反超一趟整表扫描；攒满
    `USER_TOKEN_LAZY_LIMIT` 个不同的键就一次性建表、之后不再逐键取（阈值怎么来的
    见那个常量的注释）。这条只服务 `display`：`resolve` 找的是**一个** token，不因它
    改成物化整表。

    ## 不建段（原来那条理由保住了）

    `get_row` **不建段**：会懒建 0 字节 `<kind>.rows` 的是 `_rows_of()`，只有 `all_rows`
    那一支才走到它。所以「一条只读命令不该在盘上留下副作用」（与 `mm-relational` 的
    "空 kind 不物化行段"同一条理由）仍然成立：`all_rows` 只在 `display` 真要**退回整表**
    时才发，而且先问 `kinds()` / `live_rows()`——`user` 没有活行就一个 `all_rows` 都不发；
    `resolve` 的 `url_token` 查找走 `iter_row_payloads()`（缺段 ⇒ 空流），**一个文件都不建**。
    """

    def __init__(self, store) -> None:
        self._store = store
        #: `src_id → 显示名`：逐键记忆化（同一个键只 `get_row` 一次）。
        self._seen: dict[str, str] = {}
        #: `url_token → src_id`（`None` = 这条 token 扫过整段、确实没有）：
        #: **按 token 记忆化**，不再预建整张反查表（见 `_find_by_url_token`）。
        self._reverse: dict[str, str | None] = {}
        #: 整表映射（`None` = 还没退回；空 dict = 退回了、但表里没有活行）。
        self._whole: dict[str, str] | None = None
        #: `user` 有没有活行（`kinds()` / `live_rows()` 只问一次，都是只读、不建段）。
        self._has_rows: bool | None = None

    # ------------------------------------------------------------ 内部

    def _user_rows_present(self) -> bool:
        """`user` 在 schema 里**且有活行**——这正是旧 `_user_token_map` 返回空表的条件。"""
        if self._has_rows is None:
            store = self._store
            self._has_rows = bool("user" in store.kinds()
                                  and int(store.live_rows("user")) > 0)
        return self._has_rows

    def _find_by_url_token(self, token: str) -> str | None:
        """按 `url_token` 精确找一个 `src_id`：**字节预筛，只解析命中的那几行**。

        ## 为什么不再整表建反查表

        旧实现为了回答「这个 token 是谁」把 `user` 表整张 `all_rows()` 成
        `{url_token → src_id}`：真库 **126,308 行 / 43 MB** 逐行 `json.loads`，实测
        **1.2–1.5 s**（cProfile 里 cumtime 2.945 s）——那是 `mm-graph --seed <url_token>`
        里最大的一笔。而 `url_token` 在每一行里就是一段明文字节，所以先在**字节**上
        筛（`token.encode() in blob`，实测 43 MB 上整段扫一遍约 **0.1–0.25 s**——含整段
        读入与逐行切片，纯 `in` 判定只要 40–60 ms），只对命中的几行解析。

        ## 判据与旧表**逐个相同**

        * 命中判定仍是 `str(row.get("url_token") or src_id) == token`（取不到
          `url_token` 就退回主码，与旧的 `table.setdefault(...)` 一字不差）；
        * 取**行号序第一个**命中的（旧实现 `setdefault` 的「第一行赢」；脏数据上两行
          同 token 时，答案仍是同一行）；
        * 走完整段都没有 ⇒ `None`（调用方抛原来那句 `ValueError`，退出码 1 不变）。

        ## 「字节命中」只是必要条件，不会把非法行读成合法

        预筛只回答「这段字节里有没有这个串」。它可能**多命中**（token 恰好是另一列
        值的子串，例如 `nnbzz-75` 含 `nnbzz-7`），但多命中的行会在精确比较那一步被
        拒绝，继续往下扫；命中的行若是坏 JSON，`json.loads` 照样当场抛错，不会被当成
        「合法命中」跳过。于是**接受**一次命中的充要条件始终是「解析出的
        `url_token` 字段逐字符等于 token」，预筛只负责少解析。

        **结果按 token 记忆化**（`None` 也记）：同一个 token 只扫一遍整段。
        """
        if token in self._reverse:             # 记忆化：命中/不中都只扫一次
            return self._reverse[token]
        found: str | None = None
        if self._user_rows_present():          # 没有活行 ⇒ 空表，**一次都不扫**
            from sentidb.identity import EntityKey

            needle = token.encode("utf-8")
            # `url_token` 落盘时是明文（引擎写行用 `ensure_ascii=False`），所以普通句柄的
            # 两种形态相同；只有含引号 / 反斜杠 / 控制字符的 token 会被 JSON 转义——那
            # 时再补一个「转义形态」的针。普通 token 上 `extra is None`，逐行只多一次
            # `is None`，不改变热路径的量级。
            escaped = json.dumps(token, ensure_ascii=False)[1:-1].encode("utf-8")
            extra = None if escaped == needle else escaped
            for _row_id, blob in self._store.iter_row_payloads("user"):
                if needle not in blob and (extra is None or extra not in blob):
                    continue                   # 预筛未命中 ⇒ 这一行不可能给出这个 token
                row = json.loads(blob.decode("utf-8"))
                key = EntityKey("user", row[multimodel.PK_COLUMN])
                if str(row.get("url_token") or key.src_id) == token:
                    found = key.src_id
                    break                      # 行号序第一行赢（与 `setdefault` 同一条）
        self._reverse[token] = found           # 扫到一半抛错时**不会**缓存半份结果
        return found

    def _materialize(self) -> None:
        """逐键取数攒够阈值 ⇒ 一次性读整表，之后只查表（键值口径与旧实现逐个相同）。"""
        table: dict[str, str] = {}
        if self._user_rows_present():
            for key, row in self._store.all_rows("user"):
                table[str(key.src_id)] = str(row.get("url_token") or key.src_id)
        self._whole = table
        self._seen.clear()                # 整表在手，逐键那份副本没有用了

    # ------------------------------------------------------------ 两个动作

    def display(self, key) -> str:
        """图上节点的显示名：`url_token`，取不到就退回主码（**不从层里删掉**）。

        `key` 收 `EntityKey`（也收 `src_id` 字符串）。与旧 `_display_token` 的答案
        一字不差：`str(row.get("url_token") or src_id)`；行不存在 ⇒ `src_id`。
        """
        from sentidb.identity import EntityKey

        src_id = str(getattr(key, "src_id", key))
        if src_id in self._seen:
            return self._seen[src_id]
        if self._whole is not None:                  # 已经退回整表：不再逐键取
            text = self._whole.get(src_id, src_id)
        elif not self._user_rows_present():
            text = src_id                            # 与旧实现的"空表"同一条答案
        else:
            row = self._store.get_row(EntityKey("user", src_id))
            text = src_id if row is None else str(row.get("url_token") or src_id)
        self._seen[src_id] = text
        if self._whole is None and len(self._seen) > USER_TOKEN_LAZY_LIMIT:
            self._materialize()
        return text

    def resolve(self, token: str) -> EntityKey:
        """`url_token`（人能读）或主码 → `EntityKey`；两条都不中 ⇒ `ValueError`（**数据没有它**）。

        默认 schema 的 `user` 主码就是 token 那一列；**装载器 schema（真库用的那个）的主码
        是 32 位 hex，`url_token` 只是一列**——spec §3.2 的「内部解析成
        `EntityKey('user', token)`」只在默认 schema 上字面成立。所以这里两步：先按主码查，
        再按 `url_token` 反查（与 `querylang._resolve_follower` **同一口径**）。

        码是 **1**（`ValueError`）：ID 写法没错，是**数据没有它**——用 3 会把"去库里
        找别的"读成"你命令写错了"（与 `mm-relational --id` 的分工同一条）。
        """
        from sentidb.identity import EntityKey

        direct = EntityKey("user", str(token))
        if self._store.get_row(direct) is not None:
            return direct
        src_id = self._find_by_url_token(str(token))
        if src_id is None:
            raise ValueError(f"总库里没有 user/{token}（按 url_token 与主码都找不到）")
        return EntityKey("user", src_id)


def _graph_steps_within(store, key, args, keys) -> list:
    """区内的一步邻居：**两端都在 `keys` 里**（与 `--among` 同一份"诱导"口径）。

    `follow` 是**边**，不是工作区成员（`mm-ws-add follow` 在构造之前就被拒）：所以
    "图只走区内用户"只能解释成"**两端都在区里**"，不能解释成"边是成员"。
    """
    steps = []
    for neighbour in store.graph_layers(key, hops=1, direction=args.direction,
                                        relation=args.relation)[1]:
        if neighbour in keys:
            steps.append(neighbour)
    return steps


def _graph_layers_within(store, start, depth, args, keys) -> list[list]:
    """区内的分层 BFS（第 0 层 = 起点）：只走两端都在区里的边。

    起点不在区里 ⇒ 只有"第 0 层为空"这一种答案（**空集，不是错误**：区里就是没有它）。
    """
    layers: list[list] = [[]] if start not in keys else [[start]]
    seen = {start} if start in keys else set()
    frontier = list(layers[0]) if layers else []
    for _ in range(depth):
        nxt = []
        for key in frontier:
            for neighbour in _graph_steps_within(store, key, args, keys):
                if neighbour in seen:
                    continue
                seen.add(neighbour)
                nxt.append(neighbour)
        if not nxt:
            break
        layers.append(nxt)
        frontier = nxt
    return layers


def _graph_path_within(store, source, target, max_depth, args, keys):
    """区内的最短路（BFS + 父指针），返回节点列表或 `None`（没路径 / 端点不在区里）。"""
    if source not in keys or target not in keys:
        return None
    if source == target:
        return [source]
    parents: dict = {source: None}
    frontier = [source]
    for _ in range(max_depth):
        nxt = []
        for key in frontier:
            for neighbour in _graph_steps_within(store, key, args, keys):
                if neighbour in parents:
                    continue
                parents[neighbour] = key
                if neighbour == target:
                    path = [neighbour]
                    while path[-1] != source:
                        path.append(parents[path[-1]])
                    return list(reversed(path))
                nxt.append(neighbour)
        frontier = nxt
    return None


def _graph_among(args) -> int:
    """`mm-graph --among NAME`：**诱导子图**——只保留**两端都在**键集里的边。

    口径（`docs/superpowers/decisions.md:359`）：吃一份制品的键集，返回它们之间的边；
    **0 行是合法结果**（这个集合里没有边），与"在 N 跳内没有路径"同一档——
    研究里要的正是那种确切的否定。

    与"从每个点出发走一跳再取并"的差别是实质的：那种读法会把**只有一端在集合里**的边
    也算进来，于是"这批人之间的关注"会混进"他们关注的外人"。
    """
    from sentidb import result as result_module
    from sentidb.identity import EntityKey

    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）
    try:
        result = result_module.read_result(
            store, args.among,
            allow_stale=bool(getattr(args, "allow_stale", False)))
        foreign = sorted({kind for kind, _src_id in result.keys if kind != "user"})
        if foreign:
            raise UsageError(
                f"`--among` 要一份 **user** 的键集：这份制品里有 {' / '.join(foreign)}"
                f"（图只有 `{args.relation}` 一种关系，两端都是人）。"
                "先用换身份那一步把它变成 user，再来取边")
        keys = {EntityKey("user", src_id) for _kind, src_id in result.keys}
        region = getattr(args, "_region_keys", None)
        if region is not None:
            # `--workspace` + `--among`：两个都是"诱导集"，一起给就是**取交**
            # （"这批人" ∩ "这个区"），而不是谁顶替谁。
            keys &= region
        tokens = _UserTokens(store)
        edges: list[tuple] = []
        seen: set[tuple] = set()
        for key in sorted(keys):
            neighbours = store.graph_layers(key, hops=1, direction=args.direction,
                                            relation=args.relation)[1]
            for neighbour in neighbours:
                if neighbour not in keys:      # **这一句就是"诱导"**：另一端不在集合里就丢
                    continue
                pair = (key, neighbour)
                if pair in seen:
                    continue
                seen.add(pair)
                edges.append(pair)
        table = [[tokens.display(left), tokens.display(right)]
                 for left, right in edges]
        if args.into is not None:
            # 边行：出端身份 + 合成列 `dst`（入端的 `src_id`）。重复的 `(kind, src_id)`
            # 是**合法**的——一个出端有几条出边就有几行。
            from sentidb import result as _result_module

            rows = [{"kind": left.kind, "src_id": str(left.src_id),
                     "dst": str(right.src_id)} for left, right in edges]
            artifact = _result_module.write_result(
                store, command="mm-graph --among", name=args.into, origin="rows",
                rows=rows, columns=(), synthetic=("dst",), argv=sys.argv[1:],
                limit=len(rows), total=len(rows), force=args.force)
            _note_artifact(artifact, len(rows), json_mode=False)
        for line in _table(["from", "to"], table):
            print(line)
        print(f"# 共 {len(edges)} 条边：两端都在 `{result.name}` 的 {len(keys)} 个键里"
              f"（--direction {args.direction}、--relation {args.relation}）；"
              "0 行不是错误")
        return EXIT_OK
    finally:
        store.close()


def _graph_check_mode(args: argparse.Namespace) -> None:
    """`mm-graph` 的参数门：`--from` 已改名、三种模式恰好给一个。

    两句都是 **3**：给缺省/给两个都等于替用户猜一个模式。
    """
    if getattr(args, "from_alias", None) is not None:
        # **改名不许偷偷坏**：旧写法要给一句"已改名"，不是 argparse 的
        # "unrecognized arguments"——后者读起来像"你打错字了"，而真因是参数让位了。
        raise UsageError(
            f"`--from` 已改名 `--seed`：`--from` 这个名字留给『把一份制品换成行源』"
            f"（两者在同一位置会撞：同一个 `--from` 既可能指起点、也可能指制品名）。"
            f"把 `--from {args.from_alias}` 换成 `--seed {args.from_alias}` 即可，"
            "`--hops N` 原样不动")
    if sum([args.from_token is not None, args.path is not None,
            args.among is not None]) != 1:
        raise UsageError(
            "三种模式**恰好给一个**：`--seed TOKEN --hops N`（分层）/ "
            "`--path A B --max-depth N`（最短路）/ `--among NAME`（诱导子图）"
            "——两个都给时走哪条是猜的，一个都不给就没有遍历")


def _graph_depth(args: argparse.Namespace) -> tuple[int, str]:
    """模式成对的那一半：`--hops` / `--max-depth` 与 0…`GRAPH_MAX_DEPTH` 的边界。"""
    if args.from_token is not None:
        if args.hops is None:
            raise UsageError(
                "`--seed` 要配 `--hops N`：分层模式的两个参数是一组（不给缺省值——"
                "替用户猜一个深度，会与『图就这么深』分不开）")
        depth, label = args.hops, "--hops"
    else:
        if args.max_depth is None:
            raise UsageError(
                "`--path` 要配 `--max-depth N`：最短路模式的两个参数是一组")
        depth, label = args.max_depth, "--max-depth"
    if depth < 0:
        raise UsageError(f"{label} 不能是负数：收到 {depth}（`0` = 只有起点自己）")
    if depth > GRAPH_MAX_DEPTH:
        raise UsageError(
            f"{label} 的上限是 {GRAPH_MAX_DEPTH}：收到 {depth}（防爆的硬上限——"
            f"要更深得先有按需分页/剪枝的设计）")
    return depth, label


def _graph_layers_run(store, args, depth, label, tokens, region) -> int:
    """`--seed` 分层：取层 → 拼节点 → 落制品 → JSON / 表格两种渲染。"""
    if args.from_token is not None:
        start = tokens.resolve(args.from_token)
        if region is not None:
            layers = _graph_layers_within(store, start, depth, args, region)
        else:
            raw = store.graph_layers(start, hops=depth, direction=args.direction,
                                     relation=args.relation)
            layers = [list(raw[hop]) for hop in range(depth + 1)]
        nodes: list[dict] = []
        for hop, hop_keys in enumerate(layers):
            for key in hop_keys:
                nodes.append({"hop": hop, "kind": "user", "src_id": str(key.src_id),
                              "url_token": tokens.display(key)})
        total = len(nodes)
        artifact = _write_graph_artifact(args, store, nodes, depth=depth,
                                         mode="layers")
        if args.json:
            print(json.dumps(
                {"mode": "layers", "relation": args.relation,
                 "direction": args.direction, "depth": depth, "nodes": total,
                 "layers": [{"hop": hop,
                             "nodes": [{"kind": item["kind"],
                                        "src_id": item["src_id"],
                                        "url_token": item["url_token"]}
                                       for item in nodes if item["hop"] == hop]}
                            for hop in range(depth + 1)]},
                ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            _note_artifact(artifact, None, json_mode=True)
            return EXIT_OK
        table = [[str(item["hop"]), item["kind"], item["src_id"], item["url_token"]]
                 for item in nodes]
        for line in _table(["层", "kind", "src_id", "url_token"], table):
            print(line)
        print(f"# 共 {total} 个节点（{label} {depth}、--direction "
              f"{args.direction}；第 0 层 = 起点自己）")
        _note_artifact(artifact, total)
        return EXIT_OK


def _cmd_mm_graph(args: argparse.Namespace) -> int:
    """`mm-graph`：**多跳**图查询（BFS 最短距离分层 / 最短路）。

    ## 两种模式二选一（spec §3.2）

    * `--seed TOKEN --hops N` ⇒ 从该用户出发按跳分层；
    * `--path A B --max-depth N` ⇒ 一条最短路径，或"没有路径"。

    `TOKEN` 是**人能读的 `url_token`**（与 `FOLLOWING` 同口径）；解析的两步与码见
    `_UserTokens.resolve`。参数**成对**给：`--seed` 缺 `--hops`（或反之）⇒ 3——给缺省
    就是替用户猜一个深度，而"深度猜错了"与"图就这么深"在读数上分不开。

    ## 分层 = 最短距离恰好 k（G110）

    见 `MultiModelStore.graph_layers`：一个节点只属于一层。写成"每层重算 k 步可达"
    会让同一节点出现在多层里——那正是 `graph/traverse.py` 与 `tests/test_traverse.py`
    用一整轮换来的教训（真数据上差 1,145 个节点）。G3 专门区分这两者。

    ## 边界（spec §3.2 的表）

    * 起点/端点不在库里 ⇒ **1** + 「总库里没有 user/TOKEN」；
    * `--hops 0` ⇒ 只起点自己（第 0 层）；
    * `A == B` ⇒ 路径 `[A]`（长度 0）；
    * `--max-depth` 内没有路径 ⇒ **0** + 「在 N 跳内没有路径」（**合法结果**，不是错误）；
    * 跳数/深度 `> 6` 或负数 ⇒ **3**。

    ## 只读（`D-59 ⑧`）

    本命令**不写任何东西**：不写审计、不 commit、不建段（`_edge_segment(create=False)`
    那条路才读得到边）。G9 是这一格的守护者。
    """
    _graph_check_mode(args)
    if args.among is not None:
        # 诱导子图：**两端都在集合里**才算一条边。这不是"从每个点出发各走一跳"的并——
        # 那种读法会把"只一端在集合里"的边也算进来（`decisions.md:359` 定的形状正是本模式）。
        # `--into` / `--json` 是 C4 给**分层/最短路**加的：边表没有 `(kind, src_id)` 行身份，
        # 也没有 JSON 形状，**收下却不写就是静默撒谎**，所以在这里明确拒绝。
        # `--into` **允许**（T-06）：一条边表示成"**出端**那一行 + 合成列 `dst`"——
        # 行身份是出端的 `(kind, src_id)`（重复出现是合法的：`write_result` 不要求键唯一），
        # `dst` 是入端的 `src_id`。这样边集能落成制品，`mm-export --from` 就能把它交付出去。
        # 代价说清：**入端不是一个独立行**，所以"按入端排序/取列"这件事在制品里做不到——
        # 那是"一条边两个身份"的必然结果，不是实现缺陷。
        if args.json:
            raise UsageError(
                "`--among` 还没有 `--json` 形状：它打印的是边表——"
                "要机器读只能先落成表（这一轮没做），**不会**把表格冒充成 JSON")
        return _graph_among(args)
    depth, label = _graph_depth(args)
    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）
    try:
        from sentidb.identity import EntityKey as _EntityKey

        tokens = _UserTokens(store)
        # `--workspace`（T-02 / M2c）：图**不是版本化的**（边没有 `corpus_seq` 语义），
        # 所以区锚在这里只用来**筛成员**，不参与"读哪一版"。语义是"**两端都在区里**"
        # ——`follow` 是边、不进工作区（D-01 的暂缓节），所以不能解释成"边是成员"。
        members, _pin = _workspace_every(args)
        region = None
        if members is not None:
            region = {_EntityKey("user", src) for kind, src in members if kind == "user"}
            args._region_keys = region
            if not args.json:
                print(f"# 取景：区里 {len(region)} 个用户；只走**两端都在区里**的边"
                      "（`follow` 不进工作区；图不是版本化的，不受区锚影响）")
        if args.from_token is not None:
            return _graph_layers_run(store, args, depth, label, tokens, region)
        source = tokens.resolve(args.path[0])
        target = tokens.resolve(args.path[1])
        path = (_graph_path_within(store, source, target, depth, args, region)
                if region is not None
                else store.shortest_path(source, target, max_depth=depth,
                                         direction=args.direction,
                                         relation=args.relation))
        if path is None:
            if args.json:
                print(json.dumps({"mode": "path", "hops": None,
                                  "from": args.path[0], "to": args.path[1],
                                  "max_depth": depth, "path": []},
                                 ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")))
                return EXIT_OK
            print(f"# 在 {depth} 跳内没有路径：{args.path[0]} → {args.path[1]}")
            return EXIT_OK
        nodes = [{"hop": index, "kind": "user", "src_id": str(key.src_id),
                  "url_token": tokens.display(key)}
                 for index, key in enumerate(path)]
        artifact = _write_graph_artifact(args, store, nodes, depth=depth, mode="path")
        if args.json:
            print(json.dumps(
                {"mode": "path", "hops": len(path) - 1, "max_depth": depth,
                 "direction": args.direction,
                 "path": [{"kind": item["kind"], "src_id": item["src_id"],
                           "url_token": item["url_token"]} for item in nodes]},
                ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            _note_artifact(artifact, None, json_mode=True)
            return EXIT_OK
        shown = " → ".join(item["url_token"] for item in nodes)
        print(f"路径（{len(path) - 1} 跳）：{shown}")
        print(f"# --max-depth {depth}、--direction {args.direction}")
        _note_artifact(artifact, len(nodes))
        return EXIT_OK
    finally:
        store.close()


def _note_artifact(artifact, rows, *, json_mode=False) -> None:
    """`--into` 的那一行提示：**人读走 stdout，`--json` 走 stderr**（非 JSON 行会毁掉整份 JSON）。"""
    if artifact is None:
        return
    text = f"# 制品：{artifact}" + ("" if rows is None else f"（{rows} 行）")
    print(text, file=sys.stderr if json_mode else sys.stdout)


def _write_graph_artifact(args, store, nodes, *, depth, mode):
    """图的结果 → 制品（`origin=rows`，列 = `url_token`，合成列 = `hop`）。"""
    name = getattr(args, "into", None)
    if name is None:
        return None
    from sentidb import result as result_module

    return result_module.write_result(
        store, command="mm-graph", name=str(name), origin="rows",
        rows=[{"kind": item["kind"], "src_id": item["src_id"],
               "url_token": item["url_token"], "hop": item["hop"]} for item in nodes],
        columns=("url_token",), synthetic=("hop",),
        argv={"mode": mode, "relation": args.relation, "direction": args.direction,
              "depth": int(depth)},
        force=bool(getattr(args, "force", False)))


# ---- 开库 ----

def _app_db_path(args: argparse.Namespace) -> Path:
    """`--app-db` 的**解析 + 存在性**（`mm-*` 的旁路库路径只有这一份来源）。

    **不建库**：所有 `mm-*`（除 `--init`）都是"读已有账号"的命令，顺手建出一个空库会让
    "账号哪去了"变成一团迷雾——一个空库看起来和刚引导过的库一模一样，而真正的原因
    （`--app-db` 指错了地方）就再也看不出来了。所以 `app.db` 不在就直接说清缺哪个文件、
    该先跑哪条命令（`mm-account --init`）。也只有这一条豁免（`--init`）能建库。

    ⚠️ 每条命令会解析**两遍**（门一次、handler 一次）：`resolve_app_db` 是纯 Path 运算
    （`expanduser` + 缺省锚点），第二次的代价可以忽略；**不为它引入缓存**——缓存会让
    "同一个 Namespace 换 `--app-db` 再跑一次"这类情形看到旧路径，而那正是最难查的一类错。
    """
    path = appdb.resolve_app_db(args.app_db)
    if not path.is_file():
        raise UsageError(
            f"app.db 不存在：{path} —— 先用 `mm-account --init <name>` 引导第一个 admin")
    return path


def _require_identity(path: str | os.PathLike, conn=None, *,
                      store: str | None = None):
    """命令层的**身份解析**（T-d）：`mm-*` 在动库之前都要过这一关。

    **`cli.py` 里转调 `appdb.current_session` 只此一处**（用例
    `test_current_session_is_resolved_in_exactly_one_place` 按 AST 钉住）：身份规则
    （恰好一个有效 session、过期与未登录同码不同文案、store 绑定）在 T-c 已经定死，
    CLI 这层负责的只是"从哪个 `--app-db` 找"与"要不要校验 `--store`"。`store` 给了就
    校验绑定——"一个 app.db 只服务一个库"。

    `conn` 可以不给（门只需要身份，不需要一个连接；`current_session` 只在**出错**时才
    为了把名字写进消息而自己开一个只读连接）。`mm-logout` 与 `mm-account` 传自己的连接，
    好让消息里的标签复用同一个快照。
    """
    return appdb.current_session(path, store=store, conn=conn)


#: `status='readonly'` 能跑的**只读命令**（N-10）。白名单而不是黑名单：新加一条写命令时，
#: 忘了登记只会"只读账号跑不了它"，而不是"只读账号能写"。
#:
#: 三个**混合形态**的命令（`mm-workspace` / `mm-request` / `mm-config`）在白名单里另判模式，
#: 见 `_readonly_allowed`。
READONLY_COMMANDS = frozenset({
    "mm-info", "mm-audit", "mm-quota", "mm-config", "mm-query", "mm-relational",
    "mm-vector", "mm-events", "mm-timeline", "mm-graph", "mm-agg", "mm-hybrid",
    "mm-explain", "mm-history", "mm-status", "mm-stats", "mm-profile", "mm-version",
    "mm-workspace", "mm-request",
})


def _readonly_allowed(args: argparse.Namespace) -> bool:
    """只读账号能不能跑这条命令**的这个模式**。

    "混合形态"的命令不能只看命令名：`mm-workspace --create` 是写、
    `mm-workspace --list` 是读；`mm-config --set` 是写、`--list` 是读。
    """
    command = getattr(args, "command", "")
    if command not in READONLY_COMMANDS:
        return False
    if command == "mm-workspace":
        return bool(args.list or args.all or args.members is not None)
    if command == "mm-request":
        return bool(args.mine or args.list)
    if command == "mm-config":
        return bool(args.list)
    return True


def _require_account_usable(args: argparse.Namespace) -> None:
    """账号状态两条（N-10）：**停用**⇒ 什么都不能跑；**只读**⇒ 只放行只读命令。

    `status` **每次现查**（与角色同一条纪律）：改状态要立刻生效，不能等凭据过期。
    停用在 `authenticate` 那一关也会拒（登录都不给），这里管的是"停用之前发的凭据"。
    """
    command = getattr(args, "command", "")
    if not command.startswith("mm-") or command in ("mm-login", "mm-logout"):
        return
    if command == "mm-account" and getattr(args, "init", None) is not None:
        return
    if _anonymous_principal(args):
        # N-09：匿名只读**没有账号**，所以"账号状态"这一关不适用（能跑到这里的命令
        # 已经在白名单里；白名单之外的在登录门就被拒了）。
        return
    path = _app_db_path(args)
    session = _require_identity(path, store=getattr(args, "store", None))
    conn = appdb.connect(path)
    try:
        status = appdb.principal_status(conn, session.principal_id)
    finally:
        conn.close()
    if status == appdb.PRINCIPAL_DISABLED:
        raise UsageError(
            f"这个账号已停用（status=disabled）：任何命令都不再执行。"
            f"要恢复请 admin 用 `mm-account --enable <名字>`")
    if status == appdb.PRINCIPAL_READONLY and not _readonly_allowed(args):
        raise UsageError(
            f"{command} 会写库，而当前账号是**只读**（status=readonly）："
            "只读账号只能跑查询/列表/统计。要写请找 admin，或让 admin "
            "`mm-account --enable <名字>` 把状态改回 active")


#: 匿名（游客）在审计里的 `who`。**明确一个值**，不许 NULL / 空串：那会让"谁做的"
#: 这个问题在今天之后永远答不了。
ANONYMOUS_WHO = "anonymous"

#: 匿名**只读**能跑的命令（N-09）：**白名单**。黑名单一定会漏，而漏的方向是"多放一条"。
#:
#: 判断标准是**"匿名跑它会不会在盘上留下不知道怎么归属的记录"**：
#: * `mm-info` / `mm-stats` / `mm-profile`：纯读，不写任何东西；
#: * `mm-verify`：**纯读**（`recover="report"`，不建段、不截尾、不写盘、不写审计——
#:   见 `src/sentidb/mmcmd/verify.py:74` 自己的契约）。它**不在** `GOVERNANCE_COMMANDS`
#:   里，所以"运维动作补一条审计"那条也不适用于它；
#: * `mm-relational`：只读形态（`--into` 会写制品，见 `_anonymous_ok` 里那一行）。
#:
#: **不放**：任何写命令、任何依赖"当前用户 / 当前区"的命令（`mm-quota` 默认看自己、
#: `mm-workspace --list` 标当前区、`mm-request --mine`）、任何管理命令。
#: ⚠️ **`mm-verify` 不在这个白名单里，但它也不是 admin-only。** N-09 的裁决把它定位成
#: "**任何登录用户都能体检**"（`src/sentidb/cli.py:6441-6444`）：研究者每天要问"我这份
#: 数据质量怎么样"，关进 admin 等于取消这项能力。它与 `GOVERNANCE_COMMANDS` 的分界是
#: **会不会改盘**——体检不改盘，所以两边都不收；游客仍然不给（放进来就成了"游客能跑、
#: 登录的 `user` 反而不能"的例外，而白名单那五条的共同点正是**不依赖身份**）。
ANONYMOUS_COMMANDS = frozenset({"mm-ui", "mm-info", "mm-profile", "mm-stats", "mm-relational"})


def _anonymous_ok(args: argparse.Namespace) -> bool:
    """白名单 + 形态：`mm-relational --into` 是**写**，匿名不许。"""
    command = getattr(args, "command", "")
    if command not in ANONYMOUS_COMMANDS:
        return False
    return getattr(args, "into", None) is None


def _anonymous_principal(args: argparse.Namespace) -> bool:
    """**当前真的是匿名吗**：白名单命令 + **一条凭据都没有**。

    ⚠️ 只在"一条 session 都没有"时成立：有凭据但**过期 / ≥2 个身份不确定** ⇒ 仍然报
    原来那一句。把这两种状态糊成"匿名"，会让"我登录了却像游客"变成一个查不出的坑。
    """
    return _anonymous_ok(args) and not appdb.session_principals(_app_db_path(args))


def _require_mm_login(args: argparse.Namespace) -> None:
    """命令层**鉴权门**：只覆盖 `mm-*`，且排在分派层的所有预检**之前**（T-d / D-50）。

    `main()` 在 `_check_args` 与 handler **之前**调它。这一步的顺序是承重的：门要是排在
    handler 里，`mm-query` 会先 `parse_query`、`mm-history` 会先查 `--store` 存在性，
    于是**未登录**的调用先看到「少了 FOLLOWING」或「store 不存在」——那些是查询语言与
    库路径的细节，没认证的人还不该拿到；而且他下一步该做的是**登录**，不是改语句。

    三条豁免（D-50，理由各自写死在这里，别靠"顺手放过"）：

    * `mm-account --init`：引导第一个 admin，此时**没有任何人能是 admin**；
    * `mm-login` / `mm-logout`：**身份机制本身**——登录不能要求先登录；而 `mm-logout`
      的 `session expired` 与"≥2 有效、身份不确定"两句，恰恰要在没有有效身份时可用。

    ⚠️ **`app.db` 不存在时文案是「先 `mm-account --init`」，不是「先登录」**：没有任何账号库
    的时候，"去登录"是错的下一步。这两句的分界由 `_app_db_path` 与 `appdb.current_session`
    各自说（判据 `tests/test_appdb.py::test_mm_account_offers_the_four_modes_…`
    与 `tests/test_authz.py::test_unlogged_mm_commands_are_refused_with_the_next_step`）。
    """
    command = getattr(args, "command", "")
    if not command.startswith("mm-"):
        return                                     # doc 库 17 条不在本模型内
    if command in ("mm-login", "mm-logout"):
        return
    if command == "mm-account" and getattr(args, "init", None) is not None:
        return
    # 不给连接：门只要身份；出错时 `current_session` 会自己开一个只读连接取名字。
    path = _app_db_path(args)
    if _anonymous_ok(args) and not appdb.session_principals(path):
        # N-09：**以游客身份看总库**。白名单命令 + 一条凭据都没有 ⇒ 不拦。
        return
    _require_identity(path, store=getattr(args, "store", None))


def _require_admin(conn, principal_id: int, *, command: str = "mm-account",
                   mode: str = "") -> str:
    """**仅 admin** 那道门（`mm-account` 与 `mm-request` 共用），返回当前 principal 的名字。

    ⚠️ 它查的是**库里的 role**，不是 session 里的：session 只有 `principal_id` /
    `store_id` / `expires_at` 三个键（spec §2 定死），角色每次现查——否则降级一个账号
    要等 32 天 TTL 才生效。

    两条命令的判定逐字相同，**只差消息里的命令名**：各写一份的话，"降级要立刻生效"
    哪天只改对一处就分叉。`command` / `mode` 只影响文案，不参与判定。
    """
    row = conn.execute("SELECT name, role FROM principal WHERE id = ?",
                       (principal_id,)).fetchone()
    role = None if row is None else str(row["role"])
    if row is None or role != "admin":
        name = f"（{row['name']}）" if row is not None else ""
        label = f"{command} {mode}".strip()
        hint = "（角色在 `principal` 表里，登录不会改它）"
        if command == "mm-request":
            hint = "（--mine / --cancel 是申请人自己的模式，不需要 admin）"
        raise UsageError(
            f"{label} 只有 admin 能用（这是**权限**，不是登录状态）：当前登录的 "
            f"principal{name} 不是 admin{hint}")
    return str(row["name"])


def _audit_cell(value) -> str:
    """表格里的一格：`None` / 空串 ⇒ `—`（**列不能因为"空"而消失**，否则按表头定位列的
    读数会静默错位——`--list` 的 `当前` 列同一条理由）。"""
    if value is None:
        return "—"
    text = str(value)
    return text if text.strip() else "—"


def _cmd_mm_audit(args: argparse.Namespace) -> int:
    """`mm-audit`：读 `audit` 表（**仅 admin**），最新在前（`id DESC`），默认 `--limit 50`。

    ## 为什么这条命令非有不可

    `audit` 到今天为止**只写不读**：`git grep 'INSERT INTO audit'` 只有 `appdb.record_audit`
    一个写点，而没有任何命令读它。于是"管理员删了谁的区、批了谁的申请"这些事记在盘上、
    谁也看不到——审计的意义在没有读口时等于零。

    ## 只读（`D-59 ⑧`）

    本命令**不写 `audit`**，也**不 commit**：读命令不写审计。把"我查过审计"也记一笔听起来
    很完整，但那会让一条只读命令在 `--limit 0` 下改变库的内容（A6 就是这一格的守护者：
    跑前后 `audit` 的行数 / `MAX(id)` / `sqlite_sequence` / 文件 mtime 全不变）。

    ## 列与「（已删）」

    九列照 spec §3.3：`id / at / who / cmd / target_kind / target_src_id / seq /
    affected_rows / note`。`principal_deleted = 1` 的行在 `who` 后缀「（已删）」，**不单列**：
    这一列说的是"这个人已经不在了"，它属于"是谁"那一格，单独一列会让 9 列变 10 列而与
    spec 的列契约分叉。

    ## `--limit` 的边界（A7）

    `0` ⇒ **只数不列**（汇总行照出）；`1` ⇒ 恰好一行；`> 总行数` ⇒ 全部、不报错；
    **负数 ⇒ 3**（负数不是"不限"，是写错了——SQLite 的 `LIMIT -1` 才是"不限"，而把用户
    敲的 `-1` 当成"不限"等于静默改掉他的意思）。
    """
    if args.limit < 0:
        raise UsageError(
            f"--limit 不能是负数：收到 {args.limit}（`0` = 只数不列；不给就是 50）。"
            "要「全部」请给一个大于总行数的数，例如 --limit 100000")
    path, conn = _open_app_db(args)
    try:
        # **先身份、再角色**（与 `mm-account` 同一顺序）：未登录（3，含 `mm-login`）与
        # "不是 admin"（3，含「权限」）是两件不同的事。
        session = _require_identity(path, conn)
        _require_admin(conn, session.principal_id, command="mm-audit")
        rows, total = appdb.read_audit(conn, limit=args.limit, who=args.who,
                                       cmd_prefix=args.cmd, kind=args.kind)
        table = []
        records = []
        for row in rows:
            who = _audit_cell(row["who"])
            if int(row["principal_deleted"]):
                who = f"{who}（已删）"
            table.append([str(row["id"]), _audit_cell(row["at"]), who, str(row["cmd"]),
                          _audit_cell(row["target_kind"]),
                          _audit_cell(row["target_src_id"]), _audit_cell(row["seq"]),
                          _audit_cell(row["affected_rows"]), _audit_cell(row["note"]),
                          str(row["outcome"])])
            records.append({
                "id": int(row["id"]), "at": str(row["at"]),
                "who": None if row["who"] is None else str(row["who"]),
                "who_deleted": bool(int(row["principal_deleted"])),
                "cmd": str(row["cmd"]),
                "target_kind": None if row["target_kind"] is None else str(row["target_kind"]),
                "target_src_id": (None if row["target_src_id"] is None
                                  else str(row["target_src_id"])),
                "seq": None if row["seq"] is None else int(row["seq"]),
                "affected_rows": (None if row["affected_rows"] is None
                                  else int(row["affected_rows"])),
                "note": None if row["note"] is None else str(row["note"]),
                # T-21：`outcome` **进读口** —— 失败留在账上却看不见，等于白留。
                "outcome": str(row["outcome"]),
            })
        if args.json:
            _json_out("mm-audit", limit=int(args.limit), total=int(total),
                      filters={"who": args.who, "cmd": args.cmd, "kind": args.kind},
                      rows=records)
            return EXIT_OK
        for line in _table(["id", "at", "who", "cmd", "target_kind", "target_src_id",
                            "seq", "affected_rows", "note", "outcome"], table):
            print(line)
        print(f"# 共 {total} 行，显示 {len(rows)} 行（最新在前；`--limit 0` = 只数不列；"
              "读命令**不写**审计）")
        return EXIT_OK
    finally:
        conn.close()


def _quota_who(conn, subject: int) -> str:
    """`quota.subject` → 显示名；账号已删（历史账保留）⇒ `id=N（已删）`。

    与 `mm-audit` 的「（已删）」同一套措辞：`quota` 刻意不挂外键（`D-45`），所以
    "这一行是谁的"只能尽量给出——给不出名字时给出**id**并说明原因，比一个 `None` 或者
    一行静默消失都强（那本账正是"删账号不该连历史一起删"）。
    """
    name = appdb.principal_name(conn, subject)
    return name if name is not None else f"id={subject}（已删）"


def _quota_summary(conn, principal_id: int, day: str) -> str:
    """一个人的汇总读数：`今日次 X/日阈值 · 本月 Y/月阈值`（**阈值只从 `config` 读**）。

    与 `require_command_quota` **同一处 config、同一套键**（`quota.cmd.per_day` /
    `quota.cmd.per_month`）⇒ "改 `config` 立刻生效"是这条命令的自然结果，不是缓存刷新的
    运气。写死 500 / 10000 的实现会让"额度调过之后用户看到的剩余次数"永远是旧数。
    """
    per_day = appdb.config_int(conn, appdb.CONFIG_QUOTA_CMD_PER_DAY)
    per_month = appdb.config_int(conn, appdb.CONFIG_QUOTA_CMD_PER_MONTH)
    today = appdb._quota_used(conn, principal_id, appdb.QUOTA_BOOK_CMD, day)
    month = appdb.commands_used_this_month(conn, principal_id, day)
    return f"今日次 {today}/{per_day} · 本月 {month}/{per_month}"


def _cmd_mm_quota(args: argparse.Namespace) -> int:
    """`mm-quota`：读 `quota` 的两本账（**命令次数** + **raw 字节**）。

    ## 不是 admin 专用

    普通用户也要看"我今天还剩几次"——额度耗尽就是**命令退 3** 的真实原因，而这个数字恰恰
    是普通用户最需要知道的（spec §2 的最后一段）。所以默认模式对**任何登录者**开放，只看
    **自己的**行；`--all` / `--principal` 是 admin 的两个 opt-in 扩展。

    ## `who` 与汇总

    * 列 `who / book / day / used_cmds / used_bytes`（spec §3.4）；
    * 汇总：单人（默认 / `--principal`）⇒ 恰一行 `# 今日次 X/500 · 本月 Y/10000`；
      `--all` ⇒ **每人一行**——阈值是**每人**的，把 N 个人的数加到一个分母下，那个分母
      就是假的（spec §3.4 的"末尾一行"说的是单人那两种模式）；
    * 阈值从 `config` 读（与 `require_command_quota` 同源）；`used_bytes` **不参与任何拒绝**
      （`D-60 ①`），这里只是把账显示出来。

    ## 不改 `quota` 一个字节

    本命令只 SELECT，**不 commit、不记字节**：记账点是"转申请那一刻"（命令账）与"抓取完成
    之后"（字节账），不是"看账"这一刻。
    """
    if args.all and args.principal is not None:
        raise UsageError(
            "mm-quota 的 --all 与 --principal 只能选一个：前者列**所有** principal，"
            "后者只列一个人 —— 一次只做一件")
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn)
        principal_id = session.principal_id
        day = appdb.business_day()
        if args.all or args.principal is not None:
            # **admin 门只挂在这两个 opt-in 模式上**：默认（看自己）谁都能用。
            _require_admin(conn, principal_id, command="mm-quota",
                           mode="--all" if args.all else "--principal")
        if args.all:
            subjects: list[int] | None = None
            targets = [int(row[0]) for row in
                       conn.execute("SELECT id FROM principal ORDER BY id")]
        elif args.principal is not None:
            subjects = [appdb.resolve_principal(conn, args.principal)]
            targets = list(subjects)
        else:
            subjects = [principal_id]
            targets = [principal_id]

        rows = appdb.list_quota(conn, subjects=subjects)
        # `--all` 时**已删账号的历史账**也有明细行（`quota` 不挂外键、刻意保留）⇒ 它也要有
        # 一行汇总，否则会出现"有明细、没有定额度"的半截读数。
        for extra in sorted({int(row["subject"]) for row in rows} - set(targets)):
            targets.append(extra)

        if args.json:
            from sentidb import appdb as _appdb

            _json_out("mm-quota", day=day, mode=("all" if args.all else
                                                 ("principal" if args.principal is not None
                                                  else "self")),
                      limits={key: _appdb.config_int(conn, key)
                              for key in (_appdb.CONFIG_QUOTA_CMD_PER_DAY,
                                          _appdb.CONFIG_QUOTA_CMD_PER_MONTH,
                                          _appdb.CONFIG_QUOTA_BYTES_PER_DAY)},
                      rows=[{"who": _quota_who(conn, int(row["subject"])),
                             "subject": int(row["subject"]), "book": str(row["book"]),
                             "day": str(row["day"]), "used_cmds": int(row["used_cmds"]),
                             "used_bytes": int(row["used_bytes"])} for row in rows],
                      targets=[{"who": _quota_who(conn, subject), "subject": int(subject),
                                "summary": _quota_summary(conn, subject, day)}
                               for subject in targets])
            return EXIT_OK
        table = []
        for row in rows:
            table.append([_quota_who(conn, int(row["subject"])), str(row["book"]),
                          str(row["day"]), str(row["used_cmds"]), str(row["used_bytes"])])
        if table:
            for line in _table(["who", "book", "day", "used_cmds", "used_bytes"], table):
                print(line)
        else:
            print("# 还没有任何配额账（命令账在「转申请那一刻」+1、字节账在抓取完成后回填）")
        for subject in targets:
            label = "" if len(targets) == 1 else f"{_quota_who(conn, subject)} "
            print(f"# {label}{_quota_summary(conn, subject, day)}")
        return EXIT_OK
    finally:
        conn.close()


def _account_status(conn, path, session, *, json_mode: bool = False) -> int:
    """`mm-account --list --status`：在默认四列后**追加**五列（spec §3.2）。返回退出码。

    ## 五列各自的读数（逐列独立，谁也不复述谁）

    * `工作区数`：`count_workspaces(pid, store_id=session.store_id)`——**"当前库"只能从会话
      拿**：这条命令按 spec §2 的表格**没有 `--store`**（账号列表不该要求再敲一遍库路径），
      而一个 `app.db` 只服务一个 store ⇒ 执行者凭据里绑的那个就是当前库。**漏 `store_id`
      会跨库混算**（同一人在两个库各 1 个区会显示 2）；
    * `今日次` / `今日字节`：`quota` 的两本账**都按"今天这一格"**读（`book='cmd'` /
      `book='bytes'`）；两列读同一本账的话，"申请 1 次"与"抓 1 次"就分不开了；
    * `本月次`：`commands_used_this_month`（`substr(day,1,7)` 求和）——**跨日**才是它与
      `今日次` 的差别所在：同一天里两列永远同值，所以判据必须种一行**本月另一天**的账，
      否则"本月次复述今日次"这条变异**测不出来**；
    * `凭据`：`appdb.session_status` ⇒ `有效至 <ISO>` 或 `—`。**措辞是硬的**：session 文件是
      **凭据**，不是活连接（库里没有心跳概念），所以**不许写「在线」**。

    ## 为什么单独一个 helper、而不是在默认列表里加列

    默认四列（`id / name / role / created_at`）是**既有输出契约**：`--status` 缺席时那条路径
    一个字都不动。写成"永远取九列、`--status` 只截断"的话，默认表头就会随状态列的改动漂，
    而**今天没有任何用例钉住它**（见计划 T-2 的 `④`）。
    """
    day = appdb.business_day()
    rows = []
    records = []
    for row in conn.execute("SELECT id, name, role, created_at FROM principal ORDER BY id"):
        principal_id = int(row["id"])
        credential = appdb.session_status(path, principal_id)
        workspaces = int(appdb.count_workspaces(conn, principal_id,
                                                store_id=session.store_id))
        today_cmds = int(appdb._quota_used(conn, principal_id, appdb.QUOTA_BOOK_CMD, day))
        month_cmds = int(appdb.commands_used_this_month(conn, principal_id, day))
        today_bytes = int(appdb._quota_used(conn, principal_id, appdb.QUOTA_BOOK_BYTES, day))
        rows.append([
            str(row["id"]), str(row["name"]), str(row["role"]),
            str(appdb.principal_status(conn, principal_id)),
            str(row["created_at"]),
            str(workspaces), str(today_cmds), str(month_cmds), str(today_bytes),
            "—" if credential is None else f"有效至 {credential.expires_at.isoformat()}",
        ])
        records.append({
            "id": principal_id, "name": str(row["name"]), "role": str(row["role"]),
            # **状态必须出现在列表里**：`--disable` 是这一屏自己做的动作，
            # 做完之后看不见结果，那个功能就是半残的。读 `principal.status`
            # 与登录门用的是同一个函数（`_require_account_usable` 也读它）。
            "status": str(appdb.principal_status(conn, principal_id)),
            "created_at": str(row["created_at"]), "workspaces": workspaces,
            "cmd_today": today_cmds, "cmd_month": month_cmds, "bytes_today": today_bytes,
            # 凭据 = session 文件存在且未过期。**不写「在线」**：库里没有心跳概念。
            "credential_expires_at": (None if credential is None
                                      else credential.expires_at.isoformat()),
        })
    if json_mode:
        _json_out("mm-account", mode="status", total=len(records), items=records)
        return EXIT_OK
    for line in _table(["id", "name", "role", "状态", "created_at", "工作区数", "今日次",
                        "本月次", "今日字节", "凭据"], rows):
        print(line)
    print("# 工作区数只数**当前 store**、只数**拥有**的区；凭据 = <app-db 目录>/.sentidb/"
          "<id>.session 存在且未过期（**不是「在线」**：session 是凭据，库里没有心跳）")
    return EXIT_OK


def _account_check_modes(args: argparse.Namespace) -> None:
    """四个（现在七个）模式**恰好一个**；`--status` 只是 `--list` 的附加开关。"""
    modes = [name for name, given in (("--init", args.init is not None),
                                      ("--add", args.add is not None),
                                      ("--list", bool(args.list)),
                                      ("--remove", args.remove is not None),
                                      ("--disable", args.disable is not None),
                                      ("--enable", args.enable is not None),
                                      ("--passwd", args.passwd is not None)) if given]
    if not modes:
        # 不靠 argparse 的互斥组一个人扛：它给的是英文的"one of … is required"，
        # 而这里要的是"四个模式各做什么"——顺带把 `--init` 那句免登录说清楚。
        raise UsageError(
            "mm-account 需要 --init / --add / --list / --remove **之一**："
            "--init <name> 引导第一个 admin（**不需要登录**，仅空表时可用）；"
            "--add <name> / --list / --list --status / --remove <name|id> 仅 admin")
    if len(modes) > 1:
        # **不挑优先级**：静默忽略用户明确给出的参数，等于让他以为做了两件事。
        raise UsageError(
            f"mm-account 的模式只能选一个：收到 {' / '.join(modes)}"
            "（--init 引导 / --add 建账号 / --list 列表 / --remove 删账号 是四件不同的事，"
            "一次只做一件）")
    if getattr(args, "status", False) and not args.list:
        # `--status` **不是第 5 个模式**，是 `--list` 的附加开关：进 modes 列表的话
        # `--list --status`（唯一正确用法）会被判成"两个模式"⇒ 3。
        raise UsageError(
            "--status 是 --list 的附加开关：它给 `mm-account --list` **追加**状态列。"
            "单独给 --status 不列任何账号 —— 请写 `mm-account --list --status`")


def _account_init(args: argparse.Namespace) -> int:
    """`--init`：引导第一个 admin（空表豁免；口令与 `--role` 在开库**之前**判）。"""
    if args.init is not None:
        if args.role is not None:
            # `--init` 建的**永远是 admin**（`bootstrap_admin` 定死的）：`--role user` 跟着
            # `--init` 敲时不能静默忽略——那会让用户以为建的是普通账号，实际拿到管理员。
            raise UsageError(
                "--role 只用于 --add：--init 引导的**永远是第一个 admin**（空表才能引导）")
        candidate = args.password if args.password is not None else os.environ.get(
            appdb.SENTIDB_PASSWORD_ENV)
        # 口令判定**只此一处**（`appdb.require_password`）：CLI 这层只负责"从哪拿"
        # 与消息里点名两个来源；"空串不算口令"这条规则不在这里另写一遍。
        password = appdb.require_password(
            candidate, hint=f"用 --password，或环境变量 {appdb.SENTIDB_PASSWORD_ENV}")
        path = appdb.resolve_app_db(args.app_db)
        principal_id = appdb.bootstrap_admin(path, args.init, password)
        # 回显**落库后的名字**（`bootstrap_admin` 会 strip）：回显 raw 输入会让
        # "输出说 alice、库里是 '  alice  '"这种事在用户眼前发生一次
        if args.json:
            _json_out("mm-account", mode="init", outcome="ok", who=args.init.strip(),
                      id=int(principal_id), app_db=str(path))
            return EXIT_OK
        print(f"已引导管理员：{args.init.strip()}（id={principal_id}，app.db：{path}）")
        return EXIT_OK


def _account_list(conn, path, session, args) -> int:
    """`--list`（`--status` 追加五列）：读 `principal` 表，不打口令的任何一列。"""
    if args.list:
        if args.status:
            return _account_status(conn, path, session, json_mode=args.json)
        records = [{"id": int(row["id"]), "name": str(row["name"]),
                    "role": str(row["role"]), "created_at": str(row["created_at"])}
                   for row in conn.execute(
                       "SELECT id, name, role, created_at FROM principal ORDER BY id")]
        if args.json:
            # 批量读挂在写命令下 ⇒ 照 `mm-status` 的 `items`（T-20 形状 2）。
            _json_out("mm-account", mode="list", total=len(records), items=records)
            return EXIT_OK
        rows = [[str(item["id"]), str(item["name"]), str(item["role"]),
                 str(item["created_at"])] for item in records]
        for line in _table(["id", "name", "role", "created_at"], rows):
            print(line)
        return EXIT_OK


def _account_add(conn, path, session, args) -> int:
    """`--add`：建账号（role 缺省 user）+ 审计，同一个提交点。"""
    if args.add is not None:
        candidate = args.password if args.password is not None else os.environ.get(
            appdb.SENTIDB_PASSWORD_ENV)
        password = appdb.require_password(
            candidate, hint=f"用 --password，或环境变量 {appdb.SENTIDB_PASSWORD_ENV}")
        # `--role` 缺省 None ⇒ `user`：给 admin 必须显式写出来（`create_principal`
        # 的缺省也是 user，同一条理由——静默提权是最不该埋在缺省值里的东西）。
        role = args.role or "user"
        principal_id = appdb.create_principal(conn, args.add, password, role=role)
        _audit(conn, session, "mm-account --add", affected_rows=1,
               note=f"id={principal_id} name={args.add.strip()} role={role}")
        conn.commit()                       # 事务边界属于调用方（`create_principal` 不提交）
        if args.json:
            # 回执：**做了什么**（add）+ **结果**（id / role），不是 `ok:true`。
            _json_out("mm-account", mode="add", outcome="ok",
                      who=args.add.strip(), id=int(principal_id), role=str(role),
                      app_db=str(path))
            return EXIT_OK
        print(f"已添加账号：{args.add.strip()}（id={principal_id}，role={role}，"
              f"app.db：{path}）")
        return EXIT_OK


def _account_toggle(conn, session, args) -> int:
    """`--disable` / `--enable`：改状态 + 审计，同一个提交点。"""
    if args.disable is not None or args.enable is not None:
        target = appdb.resolve_principal(
            conn, args.disable if args.disable is not None else args.enable)
        name = appdb.principal_name(conn, target) or str(target)
        wanted = (appdb.PRINCIPAL_DISABLED if args.disable is not None
                  else appdb.PRINCIPAL_ACTIVE)
        verb = "停用" if args.disable is not None else "恢复"
        before = appdb.set_principal_status(conn, target, wanted)
        _audit(conn, session, f"mm-account --{verb.replace('恢复', 'enable').replace('停用', 'disable')}",
               affected_rows=1, note=f"id={target} name={name} status {before} → {wanted}")
        conn.commit()
        if args.json:
            _json_out("mm-account",
                      mode=("disable" if args.disable is not None else "enable"),
                      outcome="ok", who=name, id=int(target),
                      status_before=before, status_after=wanted,
                      changed=before != wanted)
            return EXIT_OK
        print(f"已{verb}账号：{name}（id={target}；status: {before} → {wanted}）"
              + ("；它已有的凭据下次调用就会被拒（状态每次现查）"
                 if wanted == appdb.PRINCIPAL_DISABLED else ""))
        return EXIT_OK


def _account_passwd(conn, path, session, args) -> int:
    """`--passwd`：换口令（必然换盐）+ 审计 + 强制失效旧凭据。"""
    if args.passwd is not None:
        target = appdb.resolve_principal(conn, args.passwd)
        name = appdb.principal_name(conn, target) or str(target)
        candidate = args.password if args.password is not None else os.environ.get(
            appdb.SENTIDB_PASSWORD_ENV)
        password = appdb.require_password(
            candidate, hint=f"用 --password，或环境变量 {appdb.SENTIDB_PASSWORD_ENV}")
        # 换口令**必然换盐**（`change_password` 里走 `hash_password`，盐只有那一处生成）。
        appdb.change_password(conn, target, password)
        _audit(conn, session, "mm-account --passwd", affected_rows=1,
               note=f"id={target} name={name}（盐已换、凭据全部作废）")
        conn.commit()
        # **强制失效**：改口令通常意味着"我认为它泄露了"⇒ 旧凭据必须立刻不能用。
        invalidated = appdb.delete_session(path, target)
        if args.json:
            _json_out("mm-account", mode="passwd", outcome="ok", who=name,
                      id=int(target), salt_rotated=True,
                      session_invalidated=bool(invalidated))
            return EXIT_OK
        print(f"已改口令：{name}（id={target}）；盐已换，旧凭据一律失效"
              + ("，已删掉那份 session 文件" if invalidated else ""))
        return EXIT_OK


def _cmd_mm_account(args: argparse.Namespace) -> int:
    """`mm-account` 的四个模式：`--init` 引导，`--add` / `--list` / `--remove` 仅 admin。

    `--init <name>` 是**引导**这一格的唯一豁免（D-50 的三条豁免里的一条，另两条是
    `mm-login` / `mm-logout`，见 `_require_mm_login`）：第一个账号存在之前，没有任何人
    能是 admin，把这条命令也挂上鉴权就等于谁都进不来。豁免的边界是**表为空**——表里已经
    有账号时再 `--init` 一律拒（退出码 3），不拒的话任何人敲一条命令就能拿回管理员。
    口令由 `--password` 或环境变量 `SENTIDB_PASSWORD` 给，**没有默认口令**；两者都没有
    时**在打开/创建 `app.db` 之前**就拒（判据要求"且不建库文件"）。

    **四个模式互斥**（R10）：同时给两个及以上 ⇒ 3。不互斥的后果是**优先级**在替用户做
    决定——`--add dave --remove bob` 会静默只加 dave、`--list --add erin` 会静默不建
    erin，而两次都退 0、一句提示都没有。

    另外三个模式**仅 admin**（spec §6.1 的 `mm-account` 那一行）：身份由 `_require_identity`
    解析（未登录 ⇒ 3），角色由 `_require_admin` 现查（user ⇒ 3）。三种动作的落点：

    * `--add`：`appdb.create_principal`（role 缺省 **user**——给 admin 要显式 `--role admin`，
      缺省值是最容易被忘掉的那条路，把权限放在那里等于静默提权）；
    * `--list`：读 `principal` 表（id / name / role / created_at），**不打口令的任何一列**；
      `--list --status` 在四列后**追加五列**（工作区数 / 今日次 / 本月次 / 今日字节 / 凭据，
      实现在 `_account_status`）。`--status` **不是第 5 个模式**：它是 `--list` 的附加开关，
      单独给 ⇒ 3（否则用户以为看到了账号，其实一张表都没打）；
    * `--remove`：调 T-b 的 `appdb._purge_principal`（状态全删、`audit` 与 `quota` 历史留）。
      **删最后一个 admin ⇒ `UsageError`（3）**：表非空之后 `--init` 不再可用，最后一个
      admin 没了库就**永久只能读**——所以这一格不是"照顾某个人"，是保住引导这条路。
    """
    _account_check_modes(args)
    if args.init is not None:
        return _account_init(args)

    path, conn = _open_app_db(args)
    try:
        # 顺序：**先身份、再角色**。未登录与"不是 admin"是两件事（都落 3、文案不同）：
        # 前者要做的是 mm-login，后者要做的是换个人来。
        session = _require_identity(path, conn)
        _require_admin(conn, session.principal_id)
        if args.list:
            return _account_list(conn, path, session, args)
        if args.add is not None:
            return _account_add(conn, path, session, args)
        if args.disable is not None or args.enable is not None:
            return _account_toggle(conn, session, args)
        if args.passwd is not None:
            return _account_passwd(conn, path, session, args)

        target = appdb.resolve_principal(conn, args.remove)
        row = conn.execute("SELECT name, role FROM principal WHERE id = ?",
                           (target,)).fetchone()
        if row is None:
            # `resolve_principal` 的两条路径都校验存在性了 ⇒ 这一句是**竞态**的兜底
            # （查完到读之间被另一个进程删掉）：宁可说"没有这个账号"，也不要 TypeError。
            raise UsageError(
                f"没有这个账号：{args.remove}（可能在这一次命令期间被别人删掉了；"
                "`mm-account --list` 能看到当前还在的账号）")
        name, role = str(row["name"]), str(row["role"])
        if role == "admin":
            admins = int(conn.execute(
                "SELECT COUNT(*) FROM principal WHERE role = 'admin'").fetchone()[0])
            if admins <= 1:
                raise UsageError(
                    f"不许删最后一个 admin（{name}）：删了之后 `principal` 表仍然非空 ⇒ "
                    "`mm-account --init` 不再可用，而这个库又没有任何 admin ⇒ 永久只能读。"
                    "要换管理员请先 `--add --role admin` 另一个人，再删这个")
        # 其余清理（工作区 / 成员 / 申请 / session 文件 / audit 置位）只有一份实现：
        # T-b 的 `_purge_principal`。这里只负责"谁有权删"与"最后一个 admin 不许删"。
        #
        # **执行者快照必须在 purge 之前取**（R1）：`_purge_principal` 自己 `BEGIN…commit`，
        # 而自删账号时它删的正是执行者——purge 之后再 `principal_name(session.principal_id)`
        # 只会拿到 None（然后退 1、账号已删、审计缺失）。
        actor_id = session.principal_id
        actor_name = appdb.principal_name(conn, actor_id)
        if actor_name is None:                     # 身份解析与 principal 表距离竞态：fail-closed
            raise ValueError(
                f"会话主体 id={actor_id} 在 principal 表里不存在：不能写一条 who 为空的审计行")
        appdb._purge_principal(conn, target)
        # 审计（T-j）：删账号是身份事件，记下**执行者**（上面那份快照）与被删主体。
        # 被删主体的历史 audit 行由 `audit_principal_deleted` 触发器置位、**保留**。
        # ⚠️ **自删那一格不是同一事务**：`_purge_principal` 自己提交，审计在它之后单独
        # 一笔（跨不了库/跨不了它的事务；登记在 D-59 ⑧）。`principal_id` 只能给 NULL：
        # 执行者已经不在 `principal` 表里，写一个悬空 id 会被 `PRAGMA foreign_keys=ON` 拒。
        same_actor = actor_id == target
        appdb.record_audit(
            conn, who=actor_name, principal_id=None if same_actor else actor_id,
            cmd="mm-account --remove", affected_rows=1,
            note=(f"id={target} name={name} role={role}（执行者即被删账号："
                  f"who 为快照名、principal_id 置 NULL）" if same_actor
                  else f"id={target} name={name} role={role}（其 audit 行保留，principal_id 置 NULL）"))
        conn.commit()
        if args.json:
            _json_out("mm-account", mode="remove", outcome="ok", who=name,
                      id=int(target), role=role, self_deleted=bool(same_actor))
            return EXIT_OK
        print(f"已删除账号：{name}（id={target}）；它拥有的工作区与成员行一并删除，"
              f"audit 与 quota 历史保留")
        return EXIT_OK
    finally:
        conn.close()


def _open_app_db(args: argparse.Namespace):
    """`mm-*` 打开**旁路库**的唯一入口（`mm-login` / `mm-logout` 与 `mm-account` 都用它）。

    路径与"库必须在"这件事的**唯一来源**是 `_app_db_path`（门也用同一个）；这里只负责
    连上去 + 建表。**不建库**：顺手建出一个空库会让"账号哪去了"变成一团迷雾——一个空库
    看起来和刚引导过的库一模一样，而真正的原因（`--app-db` 指错了地方）就再也看不出来了。
    只有 `--init`（`bootstrap_admin`）能建库。

    建表仍是幂等的（`ensure_schema`）：空库与 T-b 之后建的库都走同一条路。

    **老库的 M2a 迁移也在这里**（`_migrate_workspace_pin`）：`workspace` 表缺
    `corpus_seq` / `last_entered_at` 时补上，并把老区钉到**当前 head**。它是这个文件里
    "迁移只在开库这一处发生"的落点——散到各个 handler 里改列，第一次漏掉的那条命令
    就会在别人机器上抛 `no such column`。
    """
    path = _app_db_path(args)
    conn = appdb.connect(path)
    try:
        appdb.ensure_schema(conn)
        _migrate_workspace_pin(conn, args)
    except BaseException:
        conn.close()
        raise
    return path, conn


def _migrate_workspace_pin(conn, args: argparse.Namespace) -> None:
    """老库补 `corpus_seq` / `last_entered_at`（M2a），并把老区钉到当前 head。**会提交**。

    **"迁过没有"的唯一标记是"列在不在"**（`appdb.workspace_pin_columns_missing`）：
    列已在 ⇒ 立刻返回，一个字节都不写、也不去开语料库。所以它在每条命令上都跑得起，
    幂等是构造出来的（不需要版本号 / `config` 标记）。

    **老区的初值是当前 head，不是 0**：0 会让它们永远"落后于全部"（D-02 的初值口径）。
    head 只有语料库知道，而 `appdb` **不持有** store ⇒ 这里由**调用方**读一次传进去
    （与 `create_workspace(store_head=…)` 同一条分工）。

    **没有 `--store` 的命令（`mm-config` / `mm-quota` / `mm-audit`）先不迁**：它们不读
    这两列，而下一条带 `--store` 的命令会把它补上——比在这里替用户猜一个库要好。
    """
    if not appdb.workspace_pin_columns_missing(conn):
        return
    store_dir = getattr(args, "store", None)
    if not store_dir:
        return
    store = _open_mm_store(args)
    try:
        head = int(store.head)
    finally:
        store.close()
    appdb.migrate_workspace_columns(conn, store_head=head)
    conn.commit()


#: **运维/治理面**的四条（T-19）：仅 admin，且每次成功动作写一条审计。
#:
#: 它们改的是**库本身**（重建索引 / 回收段 / 写快照 / 灌数据），不是"谁的工作区"
#: ——所以门与 `mm-account` / `mm-config` 同一档（查**库里现查**的 role），而不是与
#: `--rename` 那种 owner 口径同档。
#: ⚠️ **`mm-verify` 不在这里**（N-09 的裁决）：它是**只读体检**——不改变库内容。
#: 把它关到 admin，普通用户就失去了"自己检查数据质量"的能力，而这正是研究者每天要问的；
#: 它也撞了 `D-59 ⑧`（**读命令不写审计**）：T-19 之后它既被当运维命令、又是个读命令。
#: 所以：**所有登录用户都能体检**（含 `user`），admin 另加四条**会改盘**的命令。
#: 四条的共同点只有一条：**它们会改动或复制盘上的东西**。
GOVERNANCE_COMMANDS = frozenset({"mm-rebuild", "mm-compact",
                                "mm-snapshot", "mm-import"})


#: 支持 `--json` 的命令（T-20）。**业务失败**（配额不足 / 申请不存在 / 规模超限）也出
#: JSON：那是**结果**，不是**用法错误**——后者仍然只在 stderr 说人话（`argparse` 那一档）。
#: 名单从解析器**算**（`_json_capable_commands`），不手抄第二份。
def _json_enabled(args) -> bool:
    return bool(getattr(args, "json", False))


def _handler_command(args) -> str | None:
    """子命令名（`mm-verify` 这种）——从 handler 函数名派生：`_cmd_mm_verify` → `mm-verify`。

    派生而不是再维护一张表：那张表每加一条命令都要记得改，漏了的表现是"门不生效"
    （没有任何东西会报错）。
    """
    handler = getattr(args, "handler", None)
    name = getattr(handler, "__name__", "")
    if not name.startswith("_cmd_"):
        return None
    return name[len("_cmd_"):].replace("_", "-")


def _require_governance_admin(args, command: str) -> None:
    """运维面的**权限门**（T-19）：仅 admin，且**先于任何动作**（打不开库就不动库）。

    这**四条**原来任何登录用户都能跑：`mm-rebuild` 重写索引、`mm-compact` 回收段、
    `mm-snapshot` 复制盘上已提交的字节、`mm-import` 灌数据。它们都不是"某个人的
    工作区"，所以判定是"你在库里是不是 admin"，与 `mm-account` 同一句
    `_require_admin`（降级立刻生效）。

    ⚠️ **`mm-verify` 曾经也在这份名单里，N-09 又把它移了出去**：它只读、不写盘、
    不写审计（`src/sentidb/mmcmd/verify.py:74`），收进 admin 就等于让研究者失去
    "每天问一次自己数据质量"的能力。现在它是"任何登录用户都能跑"（`src/sentidb/cli.py:6441-6444`）；
    与这四条的分界只有一条：**会不会改动或复制盘上的东西**。
    """
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=getattr(args, "store", None))
        _require_admin(conn, session.principal_id, command=command)
    finally:
        conn.close()


def _record_governance_audit(args, command: str) -> None:
    """成功之后补一条审计（T-19）。**审计写失败不许把已经做成的动作改写成错误**。

    `affected_rows` 给 **`None`**：这四条的规模由各自的输出报（快照字节 / 回收段数 /
    重建索引数 / 导入行数），命令层去解析自己的 stdout 再报个数就是第二份真值。
    `note` 记**参数**（`dry_run` / `strict` / `out` / `file` …）+ `exit=0`：审计要能回答
    "谁在什么时候动了库、用的是哪个开关"，不是复述一遍输出。
    """
    # 匿名走不到这里：`GOVERNANCE_COMMANDS` 与 `ANONYMOUS_COMMANDS` 不相交
    # （运维面四条都会改盘，游客一条都不许跑）。真有一天交集非空，`_require_identity`
    # 会在这里当场拒绝——那比"悄悄写一条 who=anonymous 的运维审计"更该发生。

    salient = []
    for key in ("dry_run", "strict", "out", "file", "path", "force", "limit", "kind",
                "from_jsonl", "from_raw"):
        value = getattr(args, key, None)
        if value in (None, False, ""):
            continue
        salient.append(f"{key}={value}")
    note = f"{command} exit=0" + ("（" + "、".join(salient) + "）" if salient else "")
    try:
        path, conn = _open_app_db(args)
        try:
            session = _require_identity(path, conn, store=getattr(args, "store", None))
            _audit(conn, session, command, affected_rows=None, note=note)
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:                      # noqa: BLE001 - 见 docstring
        print(f"# ⚠ 审计没写成（动作已经生效）：{exc}", file=sys.stderr)


def _audit(conn, session, command: str, *, target_kind: str | None = None,
           target_src_id: str | None = None, seq: int | None = None,
           affected_rows: int | None = None, note: str | None = None,
           outcome: str = appdb.AUDIT_OK) -> None:
    """命令层**唯一的 audit 写点**：`who` 从 session 取（快照名 + `principal_id`）。**不提交**。

    `who` 是 `principal.name` 的**快照**，`principal_id` 是可信的那一半（D-45）：这两样
    都来自会话，**不是**自报的 `observed_by`（那个只能落进 `note`，且必须标 `self_declared`）。
    所以本函数连一个"观察者串"参数都不收——收了就等于给"自报冒充身份"留了一个入口。

    `cmd` 是**命令名**（`mm-corpus-add` 等），不是进程 argv：审计行要能按命令聚合。
    `seq` 是这次写完成后的库 head（没有语料提交的动作给 `None`）；`affected_rows` 是
    实际变动的行数（幂等未命中给 `0`）。

    事务边界属于调用方（与 `set_member` / `_record_bytes` 同一条）。
    """
    who = appdb.principal_name(conn, session.principal_id)
    if who is None:
        raise ValueError(
            f"audit 的会话主体 id={session.principal_id} 在 principal 表里不存在："
            "身份与账号库不同步，拒绝写一条 who 为空的审计行")
    appdb.record_audit(conn, who=who, principal_id=session.principal_id, cmd=command,
                       target_kind=target_kind, target_src_id=target_src_id, seq=seq,
                       affected_rows=affected_rows, note=note, outcome=outcome)


def _cmd_mm_login(args: argparse.Namespace) -> int:
    """`mm-login <name>`：登录，写**这个 principal 自己的** session 文件。

    三件事，顺序是承重的：

    1. **口令先校验**（`appdb.require_password` + `appdb.authenticate`）：空口令 / 错口令
       在**打开任何东西之前**就拒（判据要求"拒绝且不写凭据文件"）；
    2. **store 绑定检查**（`appdb.require_same_store`）：这个 app.db 已经绑到别的 store
       ⇒ 拒（3），且**一个字节都不写**——被拒的登录不能留下半份状态；
    3. 才写 session 文件。内容只有三个键，**口令连哈希都不放**：凭据文件能做的事只是
       "证明我已经登录过"，它不是口令仓库。

    回显 `store_id` 与过期时间：用户要能自己核对"我这次绑的是哪个库、什么时候过期"。

    ⚠️ **本命令不经过 `_open_mm_store` 的身份那道门**（`mm-*` 里与 `--init` 并列的另一条
    结构性豁免）：登录不能要求"先登录"——门要是拦在这里，引导完第一个 admin 之后谁也进不来。
    `--data-dir` 仍然没有：这条命令只碰 `app.db` 与凭据文件。
    """
    password = appdb.require_password(
        args.password if args.password is not None else os.environ.get(
            appdb.SENTIDB_PASSWORD_ENV),
        hint=f"用 --password，或环境变量 {appdb.SENTIDB_PASSWORD_ENV}")
    # `--store` 必须是一个**存在的目录**：`store_id` 是它的绝对路径的哈希，打错一个字符
    # 就把整个 app.db 绑到一个不存在的库上，而改回来的办法只有逐个 `mm-logout`。
    # 查在打开 app.db 之前：一个错的路径不该先走一遍开库。
    store = Path(args.store).expanduser()
    if not store.is_dir():
        raise UsageError(
            f"--store 不是一个存在的目录：{args.store} —— 登录要按它的**绝对路径**算"
            " store_id，路径打错会把整个 app.db 绑到一个不存在的库上"
            "（那时改回来的办法只有 `mm-logout --principal <name>`）")
    path, conn = _open_app_db(args)
    try:
        account = args.name.strip()
        principal_id = appdb.authenticate(conn, args.name, password)
        appdb.require_same_store(path, store, conn=conn)
        session = appdb.write_session(path, principal_id, store=store)
        session_file = appdb.session_path(path, principal_id)
    finally:
        conn.close()
    print(f"已登录：{account}（id={principal_id}，store_id={session.store_id}，"
          f"过期时间 {session.expires_at.isoformat()}）\n凭据文件：{session_file}")
    return EXIT_OK


def _cmd_mm_logout(args: argparse.Namespace) -> int:
    """`mm-logout`：删**本 principal** 的 session 文件（别人的一个字节都不动）。

    两种模式：

    * 不给 `--principal`：按**恰好一个有效 session** 解析身份（`appdb.current_session`，
      D-49）。这也是"过期"在命令层的出口：session 都在有效期外 ⇒ 3 且文案含
      `session expired`，与"从未登录过"（3，文案不含它）**同码不同文案**。
    * 给了 `--principal <name|id>`：只删**那一个人**的 session 文件。语义照实说：
      ① 它是两种状态的**唯一出口**——"过期绑定把换库挡住了"与"≥2 有效、命令层已经
      无法确定身份"（后者连无参 `mm-logout` 自己也会被拒）；
      ② 它**删不到数据与口令**，只能删 session 文件（`principal` 行、`workspace`、
      `quota` 历史账一个字节都不动）；
      ③ ⚠️ **CLI 没有 OS 用户身份**，"谁有权登出谁"在这里**无法强制**：bob 可以敲
      `mm-logout --principal alice` 把 alice 登出。这是 **D-49 的已知代价**，
      **不是**"删不掉别人的任何东西"——它确实能删别人的凭据；
      ④ 它会**泄露账号存在性**（"没有这个账号：x" / "x 没有登录"），spec §10 已声明
      口令与这套机制不构成安全性，课程 demo 接受这一点。
      它没有那个文件 ⇒ **3**（"没有登录"），不装作成功。
      ⚠️ 它**不校验口令、也不看过期**：这是"清理凭据"这个动作，不是登录；而它删的
      只可能是那一个 id 的 session 文件（路径由 id 拼出来）。

    名字与 id 的解析只有 `appdb.resolve_principal` 一处（`bool` / `float` / 负数 / 0
    一律拒，不 `int()` 强转——这个值决定删谁的凭据），非法取值一律 **3**。

    ⚠️ **本命令不经过 `_open_mm_store` 的身份那道门**：它自己的两条出口就是"过期"与
    "≥2 有效、命令层无法确定身份"，挂上那道门之后这两句都成了**不可达**（永远先报
    门的那一句）。`mm-logout --principal <name>` 更是给"换库被过期绑定挡住"准备的，
    要求那时必须登录等于取消唯一的出口。`--data-dir` 同样没有。
    """
    path, conn = _open_app_db(args)
    try:
        if args.principal is not None:
            principal_id = appdb.resolve_principal(conn, args.principal)
            name = appdb.principal_name(conn, principal_id) or f"id={principal_id}"
            session_file = appdb.session_path(path, principal_id)
            if not appdb.delete_session(path, principal_id):
                raise UsageError(f"{name} 没有登录：session 文件不存在（{session_file}）")
        else:
            session = _require_identity(path, conn)
            principal_id = session.principal_id
            name = appdb.principal_name(conn, principal_id) or f"id={principal_id}"
            session_file = appdb.session_path(path, principal_id)
            if not appdb.delete_session(path, principal_id):
                # 只在另一个进程正好先登出了它时发生：不装作成功。
                raise UsageError(
                    f"{name} 的 session 文件刚刚被别人删掉了（{session_file}）—— 再跑一次 "
                    "`mm-logout` 看当前状态")
    finally:
        conn.close()
    print(f"已登出：{name}（id={principal_id}），删掉了 {session_file}")
    return EXIT_OK


# ---- 线 6：`mm-workspace`（7 个模式：工作区本身，不含成员）----


def _effective_workspace(conn, principal_id: int, target: str | None, *, admin: bool,
                         store_id: str | None) -> str | None:
    """spec §3.4 的优先级实现：命令行 `target`（**覆盖**）→ `current_workspace` 表里当前
    principal 那一行 → `ws_id IS NULL` = 主工作区（**一行都没有也落这里**，不是 3）。

    **谁在用（四条）**：`mm-query` / `mm-hybrid` 的**取景**与 `mm-ws-add` /
    `mm-ws-remove` 的**目标区**共用这一处：优先级抄第二份，就会有一天一处改成"覆盖优先"、
    另一处改成"表优先"，而两次都退 0。

    ⚠️ **`mm-workspace --list` 不走这里（有意）**：它是**清点命令**——当前指针不可读时也
    必须能把现有区列出来，所以它的失败契约不同（退 **0** + stderr 告警，不是 **3**，
    R17 的裁定）。`--list` 自己解析"哪一行是当前区"，因此**不是**这条优先级的用户。

    `target` 只读：**覆盖不是切换**——"顺手把覆盖写回表"会让一次性的查询变成永久的
    换区，而用户没有同意过那件事（`_mm_workspace_view` 的判据钉这一条）。

    表里的指针**不可读**（指向已删区 / 别人的 `private` 区 / 另一个 store 的区）⇒
    `UsageError` 并给出**出口**；**不许静默退化成"全库"**——那会把"我只在这个区里"
    变成一句谎。
    """
    if target is not None:
        return appdb.resolve_workspace_target(
            conn, principal_id, target, admin=admin, store_id=store_id)
    ws_id = appdb.current_workspace(conn, principal_id)
    if ws_id is not None:
        try:
            appdb.require_workspace_readable(
                conn, ws_id, principal_id, admin=admin, store_id=store_id)
        except appdb.UsageError as exc:
            raise appdb.UsageError(
                f"{exc}；要回主工作区请 `--select {appdb.WORKSPACE_MAIN_SENTINEL}`，"
                "或 `mm-workspace --select <ws_id>` 换一个能读的区") from None
    return ws_id


def _mm_workspace_view(args: argparse.Namespace) -> tuple[str | None,
                                                          set[tuple[str, str]] | None,
                                                          int | None]:
    """`mm-query` / `mm-hybrid` / `--workspace` 的**有效工作区**、成员集与它的取景锚。

    顺序钉死（实现只有 `_effective_workspace` 一处）：命令行 `--workspace`（**覆盖**）→
    `current_workspace` 表里当前 principal 那一行 → `ws_id IS NULL` = 主工作区 →
    **一行都没有也落在主工作区**（**不是** 3）。

    返回 `(None, None, None)` = 主工作区（**不过滤**：主工作区就是全库）；否则返回
    `(ws_id, 成员集, corpus_seq)`：成员集是 `(kind, src_id 文本)`，按 `workspace_member_keys`
    的成员集语义、**并按 `corpus_seq` 截断之后**算（D-02：区钉在那一刻）。

    **`corpus_seq = 0` 回 `None`**（"没钉过"：老库还没补基线 / 夹具直调）——那时按现状
    折叠全部行，等于"钉在最新"。这不是特例：0 在库里只有一个意思（建区时库里还没有任何
    提交），而一个**有内容**的库上 0 只可能来自"还没补基线"。

    ⚠️ **`--workspace` 是覆盖，不是切换**：这里**只读** `current_workspace`，一个字节都
    不写——判据 `test_the_workspace_override_filters_the_query_but_never_writes_the_table`
    钉这一条。

    ⚠️ **名次预算是过滤前**的：一个区的成员可能不在全库 top-k 里 ⇒ 输出的行数可能
    少于成员数。本函数只保证"输出的每一行都是该区成员"；要更全就把那条命令自己的旋钮
    调大（`mm-hybrid` 是 `-k`，`mm-query` 是语句里的 `TOP n`——它**没有** `-k`）。
    （`IN workspace` 的语法不归本篇：spec-3，P11b 因此仍 BLOCKED。）
    """
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=getattr(args, "store", None))
        admin = appdb.principal_role(conn, session.principal_id) == "admin"
        # 工作区的 store_id 只认**当前库**：换库之后旧区不该再被读到（它的 member 行
        # 会拿去过滤新库的序号空间——`require_same_store` 的 docstring 写的就是这件事）。
        ws_id = _effective_workspace(
            conn, session.principal_id, getattr(args, "workspace", None),
            admin=admin, store_id=appdb.store_id(args.store))
        if ws_id is None:
            return None, None, None
        pin = appdb.workspace_corpus_seq(conn, ws_id)
        as_of = pin if pin > 0 else None
        return ws_id, appdb.workspace_member_keys(conn, ws_id, as_of=as_of), as_of
    finally:
        conn.close()


def _pin_view(store, pin: int | None):
    """`0 < pin < head` ⇒ `read_at(pin)` 的**只读视图**；其余 ⇒ `None`（不取景）。

    `pin == head` 与"不取景"是**同一个结果**（D-02：内容不变、`--update` 才变），所以
    不去开视图（省掉每次都按版本账展开一遍）。
    `pin in (None, 0)` = 没钉过：沿用现状（折叠/读取都按当前版）。
    """
    if pin is None or pin <= 0 or pin >= int(store.head):
        return None
    return store.read_at(int(pin))


def _pin_rows(store, view, rows: list, kind: str) -> list:
    """把**已经在结果里的行**换成 `view` 那一版的正文（D-02：读区里任何一条都按锚取景）。

    只做**点查**：`O(返回行数)` 次 `view.get_row`（区有 1000 键硬上限，返回行数只会更少），
    **不重排、不重扫**——名次与向量仍是当前版的。这正是 D-02 记下的那条代价：正文在
    `corpus_seq` 之后被改过时，读到的正文与检索用的向量不对应；本批**不**重算向量，
    而是在取景生效时打一行说明（见各调用点）。

    在那一版里**还不存在**的行（`get_row` 为 `None`）**丢掉**：它当时确实不在库里。
    """
    from sentidb.identity import EntityKey

    kept = []
    for row in rows:
        at = view.get_row(EntityKey(kind, row["src_id"]))
        if at is None:
            continue
        kept.append({**row, **at})          # `at` 没有 `score` 之类的派生列：并集保留它们
    return kept


def _workspace_updatable(store, ws_id: str, members: set[tuple[str, str]],
                         pin: int) -> int:
    """**N-03**：区内有多少条成员在 `pin` 之后**又被观测过**（有新版本）。

    判据是**版本账**，不是"读两遍比字节"：`history_of(key)` 每个键按
    `versions-by-key.tsv` 的区间展开一次，`max(seq) > pin` 即"这一条有更新版"。

    **代价：`O(成员数)` 次 `history_of`**（每个键一次区间展开 + 至多几次行字节读）。
    区有 1000 键硬上限 ⇒ 最多 1000 次，**不是**全库扫描；但它也不是常数时间——
    所以只在**单个区**上算（`--update` / `--update --dry-run`），不在 `--list` 里
    对每个区都算一遍。
    """
    from sentidb.identity import EntityKey

    newer = 0
    # **一个段缓存贯穿整个循环**：不传的话，每个成员都会新开一次段并 _scan() 整份行段
    # ⇒ O(成员数 × 行数)。13,910 个成员时实测 69–81 s 全花在这里（cProfile：_read_at
    # 1.06 亿次、_scan() 占 210 s / 230 s）。共享之后同一个 kind 只扫一次。
    # ⚠️ 上面那句「区有 1000 键硬上限」是**过时的假设**：这份库的区有 13,910 个成员，
    # 不能靠"最多 1000 次"把这件事算成常数。
    segments: dict = {}
    try:
        for kind, src_id in members:
            versions = store.history_of(EntityKey(kind, src_id), segments=segments)
            if versions and max(int(item.seq) for item in versions) > pin:
                newer += 1
    finally:
        for opened in segments.values():
            opened.close()
    return newer


def _filter_to_workspace(rows: list, members: set[tuple[str, str]] | None,
                         kind: str, ws_id: str | None) -> list:
    """按工作区成员集过滤结果行；`members is None`（主工作区）原样返回。

    这里**只做过滤**，不改查询与计划：工作区是"这个人在看哪一撮 key"的口径，不是新语法。
    """
    if members is None:
        return rows
    kept = [row for row in rows if (kind, str(row["src_id"])) in members]
    if rows and not kept:
        # 空结果与"区里确实没有"要说得清：这里给的是"过滤前有 N 条、过滤后没有"。
        print(f"# 工作区 {ws_id} 内没有命中项（过滤前 {len(rows)} 条）", file=sys.stderr)
    return kept


def _reject_main_target(ws_id: str, action: str) -> None:
    """`main` 是**主工作区**的哨兵，不是一条区记录 ⇒ 改名 / 删除 / 共享它都该说清这一点。

    不给这句的话用户拿到的是「没有这个工作区：main」，会以为是打错了一个 ws_id；
    而真相是"主工作区不入表"——它没有可改名/删除/共享的内容，`--select main` 才是切回它。
    """
    if str(ws_id).strip() == appdb.WORKSPACE_MAIN_SENTINEL:
        raise appdb.UsageError(
            f"{appdb.WORKSPACE_MAIN_SENTINEL!r} 是**主工作区**（它不入表，就是全库）："
            f"没有可{action}的内容。要切回主工作区请 `--select "
            f"{appdb.WORKSPACE_MAIN_SENTINEL}`")


def _mm_workspace_store_head(args: argparse.Namespace) -> int:
    """语料库当前的 head——只为 D-02 的 `corpus_seq` 读一次（开/关都在这里）。

    分工：`appdb` 不持有语料库（`app.db` 是旁路库），所以 head 由**命令层**读、
    当参数传下去（`create_workspace(store_head=…)` / `set_workspace_corpus_seq`）。
    """
    store = _open_mm_store(args)
    try:
        return int(store.head)
    finally:
        store.close()


def _fmt_pinned_at(store, seq: int) -> str:
    """`corpus_seq` → **观测时间**（`YYYY-MM-DD HH:MM`）。版本号**不对外**（D-02 显示口径）。

    三档：
    * `0` ⇒ 「未钉住」（建区时库里还没有提交 / 老库还没补基线）；
    * `commits.log` 里有那一笔 ⇒ 它的入库时间（原样取，不拿墙钟现造）；
    * 号在、时间读不出来（提交点允许空洞）⇒ 说清"读不出来"，**不退化成 `#N`**。
    """
    if seq <= 0:
        return "未钉住"
    at = store.committed_at(seq)
    if at is None:
        return "时间读不出来的那一版"
    return _fmt_minute(at)


def _workspace_every(args) -> tuple[set[tuple[str, str]] | None, int | None]:
    """`--workspace` 的**成员集 + 锚**（没给 ⇒ `(None, None)`）。**mmcmd 那几条命令共用**。

    `mm-agg` / `mm-events` / `mm-timeline` 都只在"哪些行进得来"这一层用工作区，所以它们
    需要的正是这两个值；`mm-relational` 走自己那份（它还要取景后的行内容）。
    """
    if getattr(args, "workspace", None) is None:
        return None, None
    _ws_id, members, pin = _mm_workspace_view(args)
    return members, pin


def _workspace_rows(store, kind: str, members: set[tuple[str, str]] | None, pin: int | None):
    """`(key, row)` 流：**成员过滤 + 锚取景**。`members is None` ⇒ 全库、当前版（原样）。

    锚那一版走 `read_at(pin).get_row(key)` **逐键点查**（`O(区在这一类里的键数)`，每区
    1000 键硬上限），与 `mm-relational --workspace` 是**同一份取景口径**——同一个区在两条
    命令里数出来的条数必须一样，否则界面上的两个数没法互相印证。

    闸门与 `_pin_view` 同一条：`pin in (None, 0)` 或 `pin >= head` ⇒ 不取景（只用成员集）。
    """
    if members is None:
        yield from store.all_rows(kind)
        return
    view = _pin_view(store, pin)
    if view is None:
        for key, row in store.all_rows(kind):
            if (str(key.kind), str(key.src_id)) in members:
                yield key, row
        return
    from sentidb.identity import EntityKey

    for member_kind, src_id in sorted(members):
        if member_kind != kind:
            continue
        row = view.get_row(EntityKey(kind, src_id))
        if row is not None:                 # 锚那一版里还不存在 ⇒ 那时它确实不在库里
            yield EntityKey(kind, src_id), row


def _mm_workspace_update(args: argparse.Namespace, conn, session, principal_id: int, *,
                         store_id: str) -> int:
    """`mm-workspace --update <ws_id>`：把这个区的 `corpus_seq` 推到**当前 head**（D-02）。

    **权限：仅 owner**（`require_workspace_owner`）。admin **不能**替别人更新——与
    `--rename` / `--share` / `--unshare` 同一格，理由也是 spec §3 那一句「admin 只能删/查，
    不能替别人改内容」：更新改的是**这个区看见什么**（区的内容），不是区的存在。admin 要看
    别人的区，用 `--members` / 查询的 `--workspace`（读面本来就允许）。

    **已经是当前 head ⇒ 退 0**，不是错误：`--share` 连敲两次是同一格（幂等不是失败），
    但审计仍留一行 `affected_rows=0`——"按了按钮"与"动了数据"是两件事。

    **读数用时间，不用 `#N`**（D-02 的显示口径）：`corpus_seq` 经 `commits.log` 换成
    入库时间、只显示到分。"几条成员"取 `workspace_size`（与 `--list` 的规模、查询的
    过滤**同一份**实现），不是 `COUNT(*)`——`op='remove'` 的行不算成员。

    **`--dry-run` 是 N-03 的读数口**：不动库，只报"观测于 … · N 条可更新 → 更新到 …"。
    `N` 是"区内有多少条成员在 `corpus_seq` 之后**又被观测过**"（按版本账逐键算，
    代价 `O(成员数)` 次 `history_of`；区有 1000 键硬上限，见 `_workspace_updatable`）。
    """
    _reject_main_target(args.update, "更新")
    row = appdb.require_workspace_owner(
        conn, args.update, principal_id, action="更新", store_id=store_id)
    ws_id = str(row["ws_id"])
    label = str(row["name"])
    before = appdb.workspace_corpus_seq(conn, ws_id)
    # 区的成员集**按它自己的锚折叠**（D-02）：`--update` 之前，这就是"区内现在看得见的
    # 那些键"；N-03 数的是其中"在锚之后又被观测过"的条数。
    members = appdb.workspace_member_keys(conn, ws_id, as_of=before if before > 0 else None)
    store = _open_mm_store(args)
    try:
        head = int(store.head)
        before_text = _fmt_pinned_at(store, before)
        head_text = _fmt_pinned_at(store, head)
        stale = _workspace_updatable(store, ws_id, members, before)
    finally:
        store.close()
    if before == head:
        _audit(conn, session, "mm-workspace --update", affected_rows=0,
               note=f"ws_id={ws_id} corpus_seq={head}（已经是当前 head，没有改动）")
        conn.commit()
        if args.json:
            _json_out("mm-workspace", mode="update", outcome="ok", ws_id=ws_id,
                      name=label, from_time=before_text, to_time=head_text,
                      changed=False)
            return EXIT_OK
        print(f"工作区「{label}」已经是最新（{head_text}）")
        return EXIT_OK
    if args.dry_run:
        # **一个字节都不写**（连审计都不写）：dry 的契约是"只看，不动"。
        if args.json:
            _json_out("mm-workspace", mode="update", outcome="ok", dry_run=True,
                      ws_id=ws_id, name=label, from_time=before_text,
                      to_time=head_text, updatable=int(stale), changed=False)
            return EXIT_OK
        print(f"工作区「{label}」：观测于 {before_text} · {stale} 条可更新 → "
              f"更新到 {head_text}（--dry-run：没有改动）")
        return EXIT_OK
    appdb.set_workspace_corpus_seq(conn, ws_id, head, store_id=store_id)
    size = appdb.workspace_size(conn, ws_id)
    _audit(conn, session, "mm-workspace --update", affected_rows=1,
           note=f"ws_id={ws_id} corpus_seq {before} → {head}（全区一起走）")
    conn.commit()                      # 事务边界属于调用方（`set_workspace_corpus_seq` 不提交）
    if args.json:
        # 「从哪个时间到哪个时间」用**观测时间**（`YYYY-MM-DD HH:MM`），不是 `#N`：
        # `corpus_seq` 是内部的提交号，界面上说的是"这个区停在什么时候"。
        _json_out("mm-workspace", mode="update", outcome="ok", ws_id=ws_id, name=label,
                  from_time=before_text, to_time=head_text, size=int(size),
                  updatable=int(stale), changed=True)
        return EXIT_OK
    print(f"已更新「{label}」：{before_text} → {head_text}")
    print(f"  {size} 条成员现在按 {head_text} 那一版取景")
    print(f"  其中 {stale} 条在 {before_text} 之后又更新过")
    return EXIT_OK


def _workspace_check_modes(args: argparse.Namespace) -> None:
    """十个模式**恰好一个**；`--dry-run` 只配 `--update`。"""
    modes = [name for name, given in (
        ("--list", bool(args.list)),
        ("--all", bool(args.all)),
        ("--members", args.members is not None),
        ("--create", args.create is not None),
        ("--select", args.select is not None),
        ("--update", args.update is not None),
        ("--rename", args.rename is not None),
        ("--delete", args.delete is not None),
        ("--share", args.share is not None),
        ("--unshare", args.unshare is not None)) if given]
    if not modes:
        raise UsageError(
            "mm-workspace 需要 --list / --all / --members / --create / --select / --update / "
            "--rename / --delete / --share / --unshare **之一**：--list 列出能看到的区；"
            "--all 列出"
            "**当前库的全部**区（仅 admin，与 --list 语义不同）；--members <ws_id> 列出"
            "该区的**成员实体**（带「在库里还有没有活行」）；--create <名字> 建一个；"
            "--select <ws_id|main> 切换当前区；--update <ws_id> 把这个区钉到当前 head "
            "（D-02 的「更新」：全区一起走）；--rename <ws_id> <新名字> / --delete <ws_id>；"
            "--share <ws_id> / --unshare <ws_id> 改可见性（仅 owner）")
    if len(modes) > 1:
        # **不挑优先级**：静默忽略用户明确给出的参数，等于让他以为做了两件事。
        raise UsageError(
            f"mm-workspace 的模式只能选一个：收到 {' / '.join(modes)}"
            "（10 个模式各做一件不同的事，一次只做一件）")
    if getattr(args, "dry_run", False) and args.update is None:
        raise UsageError(
            "`--dry-run` 只能配 `--update <ws_id>`：它是「这次更新会做什么」的预览"
            "（报「观测于 … · N 条可更新 → 更新到 …」），别的模式没有可预览的动作")


def _workspace_list_all(conn, args, principal_id, store_id) -> int:
    """`--all`（仅 admin）：列出**当前库全部**工作区，带 owner 名字。"""
    if args.all:
        # **先身份、再角色**（与 `mm-account` 同一顺序）：未登录（3，含 `mm-login`）与
        # "不是 admin"（3，含「权限」）是两件不同的事，用户下一步也不同。
        _require_admin(conn, principal_id, command="mm-workspace", mode="--all")
        admin_rows = appdb.list_all_workspaces(conn, store_id=store_id)
        table = []
        all_records = []
        for row in admin_rows:
            owner = appdb.principal_name(conn, int(row["owner"])) or (
                f"id={row['owner']}（已删）")
            size = int(appdb.workspace_size(conn, str(row["ws_id"])))
            table.append([str(row["ws_id"]), str(row["name"]), owner,
                          str(row["visibility"]), str(row["created_at"]), str(size)])
            all_records.append({"ws_id": str(row["ws_id"]), "name": str(row["name"]),
                                "owner": owner, "visibility": str(row["visibility"]),
                                "created_at": str(row["created_at"]), "size": size})
        if args.json:
            _json_out("mm-workspace", mode="list_all", total=len(all_records),
                      items=all_records)
            return EXIT_OK
        for line in _table(["ws_id", "name", "owner", "visibility", "created_at", "规模"],
                           table):
            print(line)
        print("# 当前库的全部工作区（所有 owner、所有可见性）；"
              "`--list` 仍然看不到别人的 private 区")
        return EXIT_OK


def _workspace_members(args, conn, principal_id, admin, store_id) -> int:
    """`--members <ws_id>`：成员实体 + 「在库里的状态」（要开语料库读 `get_row`）。"""
    if args.members is not None:
        # `main` 不是一条区记录 ⇒ 说清"主工作区没有成员集"，别让用户以为打错了 ws_id。
        _reject_main_target(args.members, "列出成员")
        row = appdb.require_workspace_readable(
            conn, args.members, principal_id, admin=admin, store_id=store_id)
        target = str(row["ws_id"])
        from sentidb.identity import EntityKey

        # 语料库只被**读**（`get_row` 判"有没有活行"）；入口仍是唯一那个。
        store = _open_mm_store(args)
        try:
            members = appdb.workspace_members(conn, target)
            table = []
            member_records = []
            for kind, src_id, at_seq in members:
                # 「在库里的状态」：成员行在实体被删后**保留**（写入守卫不是全称不变量），
                # 而查询看不见墓碑 ⇒ 不显示这一列，用户会问"我加了它、为什么查不到"。
                alive = store.get_row(EntityKey(kind, src_id)) is not None
                table.append([kind, src_id, str(at_seq), "活" if alive else "已删/墓碑"])
                member_records.append({"kind": str(kind), "src_id": str(src_id),
                                       "at_seq": int(at_seq), "alive": bool(alive)})
            if args.json:
                _json_out("mm-workspace", mode="members", ws_id=target,
                          total=len(member_records), items=member_records)
                return EXIT_OK
            for line in _table(["kind", "src_id", "加入于 at_seq", "在库里的状态"], table):
                print(line)
            if members:
                print(f"# 共 {len(members)} 个成员（折叠口径：按 (at_seq, m_id) 取最后一条 "
                      "op；「已删/墓碑」= 主库没有它的活行，所以查询里看不到它）")
            else:
                print("# 这个区还没有成员（空区是合法状态：`mm-ws-add` 一个实体就有了）")
        finally:
            store.close()
        return EXIT_OK


def _workspace_list(conn, args, principal_id, admin, store_id) -> int:
    """`--list`：自己的区 + `shared` 给自己的（P11a），主工作区合成一行。"""
    if args.list:
        current = appdb.current_workspace(conn, principal_id)
        stale: str | None = None
        if current is not None:
            try:
                appdb.require_workspace_readable(
                    conn, current, principal_id, admin=admin, store_id=store_id)
            except appdb.UsageError as exc:
                # 指针悬空 / 不可读 / 属于另一个 store：**不装作它在**（不标 `*`），
                # 也不悄悄改它（改表要用户同意），而是把出口写在下面的提示里。
                stale = (f"当前工作区指针 {current} 指向一个不可读/不存在的区"
                         f"（{exc}）")
        rows = appdb.list_workspaces(conn, principal_id, store_id=store_id)
        own = [row for row in rows if int(row["owner"]) == principal_id]
        shared = [row for row in rows if int(row["owner"]) != principal_id]

        list_records: list[dict] = []

        def _line(row) -> list[str]:
            owner = appdb.principal_name(conn, int(row["owner"])) or f"id={row['owner']}"
            # 非当前行也写一个 `—`：列不能因为"空"而消失，否则 `--list` 的每一列
            # 会随行漂移（按表头定位列的读数——用例里就是这么读的——会静默错位）。
            mark = "*" if current == str(row["ws_id"]) else "—"
            size = int(appdb.workspace_size(conn, str(row["ws_id"])))
            list_records.append({"ws_id": str(row["ws_id"]), "name": str(row["name"]),
                                 "owner": owner,
                                 "visibility": str(row["visibility"]),
                                 "current": mark == "*", "size": size,
                                 "main": False})
            return [str(row["ws_id"]), str(row["name"]), owner,
                    str(row["visibility"]), mark, str(size)]

        table = [["main", "主工作区", "—", "—",
                  "*" if current is None else "—", "—"]]
        list_records.append({"ws_id": "main", "name": "主工作区", "owner": None,
                             "visibility": None, "current": current is None,
                             "size": None, "main": True})
        table.extend(_line(row) for row in own)
        table.extend(_line(row) for row in shared)
        if args.json:
            # `current` 是**当前区**（`None` = 主工作区）；`stale` 是"指针坏了"的告警，
            # 人类形态打 stderr、JSON 形态放进字段里（脚本读得到才叫告警没丢）。
            _json_out("mm-workspace", mode="list", current=current, stale=stale,
                      total=len(list_records), items=list_records)
            return EXIT_OK
        for line in _table(["ws_id", "name", "owner", "visibility", "当前", "规模"], table):
            print(line)
        print("# 主工作区 = 全库（不按成员计规模；`--select main` 切回）；"
              "当前区用 * 标出；别人的 private 区不列出")
        if stale is not None:
            # **stderr**（退出码仍是 0）：这是"清点命令照常列出来，但取景坏了"的告警，
            # 不是结果的一部分。留在 stdout 会被 `2>/dev/null` 或只读 stdout 的脚本
            # 漏掉——而它说的正是"你看到的结果不是你以为的那个区"。
            print(f"# ⚠ {stale}；要回主工作区请 `--select main`，或 "
                  "`--select <ws_id>` 换一个能读的区", file=sys.stderr)
        return EXIT_OK


def _workspace_create(args, conn, session, principal_id, name, store_id) -> int:
    """`--create`：建区（`corpus_seq` = 建区那一刻的 head），**不**切当前区。"""
    if args.create is not None:
        # D-02：新区的 `corpus_seq` = **建区那一刻**的 head（看得见建区之前入库的
        # 一切、看不见之后的）。head 只有语料库知道 ⇒ 在这里读一次传进去
        # （`appdb` 不持有 store，见 `create_workspace` 的 docstring）。
        head = _mm_workspace_store_head(args)
        ws_id = appdb.create_workspace(
            conn, principal_id, args.create, store_id=appdb.store_id(args.store),
            store_head=head)
        _audit(conn, session, "mm-workspace --create", affected_rows=1,
               note=f"ws_id={ws_id} name={args.create.strip()}")
        conn.commit()                       # 事务边界属于调用方（`create_workspace` 不提交）
        current = appdb.current_workspace(conn, principal_id)
        where = "主工作区" if current is None else current
        if args.json:
            _json_out("mm-workspace", mode="create", outcome="ok", ws_id=ws_id,
                      name=args.create.strip(), owner=name, current=current)
            return EXIT_OK
        print(f"已创建工作区：{ws_id}（{args.create.strip()}，owner={name}）；"
              f"当前工作区**未变**：{where}（要切过去请 `--select {ws_id}`）")
        return EXIT_OK


def _workspace_select(conn, args, principal_id, admin, store_id) -> int:
    """`--select`：切当前区（`main` ⇒ `current_workspace.ws_id = NULL`）。"""
    if args.select is not None:
        target = appdb.resolve_workspace_target(
            conn, principal_id, args.select, admin=admin, store_id=store_id)
        appdb.set_current_workspace(conn, principal_id, target, store_id=store_id)
        conn.commit()
        if args.json:
            _json_out("mm-workspace", mode="select", outcome="ok", ws_id=target,
                      main=target is None)
            return EXIT_OK
        if target is None:
            print("已切换当前工作区：主工作区（current_workspace.ws_id = NULL）")
        else:
            print(f"已切换当前工作区：{target}")
        return EXIT_OK


def _workspace_rename(args, conn, session, principal_id, store_id) -> int:
    """`--rename`：改名（**仅 owner**；admin 不能替别人改名）。"""
    if args.rename is not None:
        ws_id, new_name = args.rename
        _reject_main_target(ws_id, "改名")
        appdb.require_workspace_owner(
            conn, ws_id, principal_id, action="改名", store_id=store_id)
        appdb.rename_workspace(conn, ws_id, new_name, store_id=store_id)
        _audit(conn, session, "mm-workspace --rename", affected_rows=1,
               note=f"ws_id={ws_id} → {new_name.strip()}")
        conn.commit()
        if args.json:
            _json_out("mm-workspace", mode="rename", outcome="ok", ws_id=ws_id,
                      name=new_name.strip())
            return EXIT_OK
        print(f"已改名：{ws_id} → {new_name.strip()}")
        return EXIT_OK


def _workspace_delete(args, conn, session, principal_id, admin, store_id) -> int:
    """`--delete`：删区（owner 或 admin）+ 审计。"""
    if args.delete is not None:
        _reject_main_target(args.delete, "删除")
        appdb.require_workspace_deletable(
            conn, args.delete, principal_id, admin=admin, store_id=store_id)
        appdb.delete_workspace(conn, args.delete, store_id=store_id)
        # `affected_rows=1` 只数**工作区行本身**；member / current_workspace / 未决申请
        # 的处置写进 note（它们的准确行数不是这条命令的读数，别在这里编一个数）。
        _audit(conn, session, "mm-workspace --delete", affected_rows=1,
               note=f"ws_id={args.delete}（成员行 / 当前指针 / 指向它的未决申请一并处置）")
        conn.commit()
        if args.json:
            _json_out("mm-workspace", mode="delete", outcome="ok",
                      ws_id=str(args.delete))
            return EXIT_OK
        print(f"已删除工作区：{args.delete}（成员行与指向它的 current_workspace 行一并删除，"
              "指向它的未决申请置 rejected；语料零字节变动）")
        return EXIT_OK


def _workspace_visibility(args, conn, session, principal_id, store_id) -> int:
    """`--share` / `--unshare`：改可见性（**仅 owner**）+ 审计。"""
    # `--share` / `--unshare`：模式判定已经保证这两者最多一个
    visibility = appdb.WORKSPACE_SHARED if args.share is not None else appdb.WORKSPACE_PRIVATE
    action = "共享" if visibility == appdb.WORKSPACE_SHARED else "取消共享"
    audit_mode = "mm-workspace --share" if args.share is not None else "mm-workspace --unshare"
    ws_id = args.share if args.share is not None else args.unshare
    _reject_main_target(ws_id, action)
    row = appdb.require_workspace_owner(
        conn, ws_id, principal_id, action=action, store_id=store_id)
    before = str(row["visibility"])
    final = appdb.set_workspace_visibility(
        conn, ws_id, visibility, store_id=store_id)
    _audit(conn, session, audit_mode,
           affected_rows=0 if before == final else 1,
           note=f"ws_id={ws_id} visibility {before} → {final}")
    conn.commit()
    if args.json:
        _json_out("mm-workspace", mode=("share" if args.share is not None else "unshare"),
                  outcome="ok", ws_id=ws_id, visibility_before=before,
                  visibility_after=final, changed=before != final)
        return EXIT_OK
    if before == final:
        print(f"工作区 {ws_id} 已经是 {final}（没有改动）")
    else:
        print(f"已{action}：{ws_id}（visibility: {before} → {final}）")
    return EXIT_OK


def _cmd_mm_workspace(args: argparse.Namespace) -> int:
    """`mm-workspace` 的 10 个模式：`--list` / `--all` / `--members` / `--create` /
    `--select` / `--update` / `--rename` / `--delete` / `--share` / `--unshare`。

    **`--update <ws_id>` 是 D-02 的唯一落点**（N-01）：把该区的 `corpus_seq` 推到当前
    head——"更新 = 全区一起走，不存在逐条刷"。加成员的抬升（`corpus_seq = max(…)`）在
    `appdb.set_member` 里，不在这里；两者合起来才是 D-02 的三条。
    权限**仅 owner**（与改名/共享同一格：admin 不能替别人改内容），读数一律用观测时间
    而不是 `#N`（见 `_mm_workspace_update`）。

    **主工作区不入表**：`--list` 给它**合成一行**（`ws_id` 显示成 `main`），`--select main`
    把 `current_workspace.ws_id` 写成 `NULL`。一行 `current_workspace` 都没有时，当前区
    就是主工作区——**不是**用法错误（spec §3.4 的最后一条）。

    **寻址只认 `ws_id`**：`--select` / `--rename` / `--delete` / `--share` / `--unshare`
    的目标都按 `ws_id` 查表；名字只用于显示（两个 owner 可以重名，按名字找会有两种解析）。

    四条权限各有可红理由（判据在 `tests/test_workspace.py`）：

    * `--rename` / `--share` / `--unshare` / `--update`：**仅 owner**——admin 也不能替别人
      改内容（更新改的是"这个区看见什么"）；
    * `--delete`：**owner 或 admin**——admin 能删别人的区，但不能改名；
    * `--list`：自己的区 + `shared` 给自己的，**别人的 `private` 区不出现**（P11a）；
    * `--create`：不自动切过去（切不切是用户的下一步）。

    **`--all` 是第 8 个模式、仅 admin**，与 `--list` **共存且语义不同**（spec 2026-11-04
    §2）：`--all` 列出**当前库全部**工作区（所有 owner、所有可见性，带 `owner` 名字），
    `--list` 的可见性**一个字都不改**。`--all` 补的洞是"admin 能 `--delete` 别人的区、
    却看不到它的 `ws_id`"——能删、看不见，等于删不掉。把 `--list` 一起放宽的写法会让
    P11a 的判据变成假的（那条判据现在由 `tests/test_admin_read.py` 的 A3 守着）。

    **`--members <ws_id>` 是第 9 个模式**：把该区的**成员实体**打出来（`kind / src_id /
    加入于 at_seq / 在库里的状态`）。它补的洞是"成员集到今天为止只被当成查询过滤器
    （`_mm_workspace_view`）算过，**没有任何命令把它打印出来**"——于是"我的区里有哪些实体"
    这一页没有后端能力，而它是工作区概念的核心。

    「在库里的状态」那一列**必须显示**：成员行在实体被删后**保留**（写入守卫不是全称
    不变量），而查询看不见墓碑 ⇒ 没有这一列，用户看到的是"我明明加了它，为什么查不到"。
    所以本模式要开**语料库**（`--store`）只为了读 `get_row`。

    规模：两条上限都从 `config` 读——每人 ≤ 20 个区（`--create` 时判，`create_workspace`）、
    每区 ≤ 1,000 个 key（`mm-ws-add` 时判，`set_member`）。`--list` 的"规模"是**成员集**里
    的 key 数（`workspace_size`：按 `(at_seq, m_id)` 取最后一条 `op`；跨 `at_seq` 的
    "加了又移出"不算），与查询过滤读的是同一个口径。

    **`--store` 必须是一个已经存在的目录**（与 `mm-query` / `mm-hybrid` / `mm-history`
    共用 `_require_store_dir`）：已登录 + 路径不存在 ⇒ **1**「store 不存在」，且**不写任何行**
    （D-52 ②）。不探的话 `--create` 会把区绑到一个**不存在的 store** 上，而 `--list`
    在库目录被移走之后照样退 0——同一类错误在两个命令上给出两种码。

    **只认当前库的区**（`workspace.store_id`）：`--list` / `--select` / `--workspace`
    都按 `appdb.store_id(args.store)` 过滤。一个 `app.db` 只服务一个 store（spec §5-1），
    换库之后旧区不再可寻址——否则它的 `member` 行会拿去过滤新库的序号空间。
    """
    _workspace_check_modes(args)
    # **写之前**先探 store：`--create` 会在 `workspace.store_id` 里记下它，路径不存在
    # 就是"把一个区绑到不存在的库"；`--list` 也落同一档（与三条语料命令同一个前置状态）。
    _require_store_dir(args.store)
    store_id = appdb.store_id(args.store)
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=args.store)
        principal_id = session.principal_id
        name = appdb.principal_name(conn, principal_id) or f"id={principal_id}"
        role = appdb.principal_role(conn, principal_id)
        admin = role == "admin"

        if args.all:
            return _workspace_list_all(conn, args, principal_id, store_id)
        if args.members is not None:
            return _workspace_members(args, conn, principal_id, admin, store_id)
        if args.list:
            return _workspace_list(conn, args, principal_id, admin, store_id)
        if args.create is not None:
            return _workspace_create(args, conn, session, principal_id, name, store_id)
        if args.update is not None:
            return _mm_workspace_update(args, conn, session, principal_id,
                                        store_id=store_id)
        if args.select is not None:
            return _workspace_select(conn, args, principal_id, admin, store_id)
        if args.rename is not None:
            return _workspace_rename(args, conn, session, principal_id, store_id)
        if args.delete is not None:
            return _workspace_delete(args, conn, session, principal_id, admin, store_id)
        return _workspace_visibility(args, conn, session, principal_id, store_id)
    finally:
        conn.close()


# ---- 线 6：`mm-ws-add` / `mm-ws-remove`（工作区的**成员集**：取景，不是语料）----


def _member_entity(args: argparse.Namespace):
    """`mm-ws-add` / `mm-ws-remove` 的实体：**一律走 `EntityKey` 归一**，不拿原始 argv。

    归一不是形式：`answer 01001` 与 `answer 1001` 是同一个实体，写进 `member.src_id` 的
    必须是归一后的 `"1001"`——拿原始 argv 落库会让同一个 key 有两种写法，而"按字符串查"
    只命中其中一种（`identity` 模块文档第 2 条就是这件事）。

    **`follow` 在构造之前就拒（3）**：它是边（复合键），而"主库有活行"对边恒假 ⇒
    `mm-ws-add follow …` 会永久转申请、每次扣配额（spec §3.3 的裁定）。让 `EntityKey`
    先撞上 `follow` 的话，用户拿到的是一句"复合键必须是二元组"（退出码 1），而不是
    这条命令该给的答案。
    """
    from sentidb.identity import EntityKey, _coerce_kind

    kind = _coerce_kind(args.kind)
    if kind is EntityKey.KIND.FOLLOW:
        raise UsageError(
            "follow 是**边**（复合键），没有行段、没有活行：它既不进工作区"
            "（`mm-ws-add` / `mm-ws-remove`），也不进语料（`mm-corpus-*`）。这几条命令收的"
            "是实体（user / question / answer / article / pin / comment）")
    return EntityKey(kind, args.src_id)


def _member_workspace(args: argparse.Namespace, conn, principal_id: int, *, admin: bool,
                      store_id: str, action: str) -> str:
    """`mm-ws-add` / `mm-ws-remove` 的目标区：`--workspace`（覆盖）→ 表里的当前区。

    **主工作区 ⇒ 3**：它不是一条区记录（就是全库），**没有成员集**可加可移；"加进主
    工作区"没有对应语义（主工作区本来就全见）。

    **仅 owner**（`require_workspace_owner`）：取景只属于 `owner`——admin 也**不能**替
    别人加/移成员（spec §3 的"admin 只能删/查，不能替别人改内容"那一格）。读不到的区
    先落 3（拒绝与空集分得开），再判 owner。
    """
    ws_id = _effective_workspace(conn, principal_id, getattr(args, "workspace", None),
                                 admin=admin, store_id=store_id)
    if ws_id is None:
        raise UsageError(
            "主工作区（全库）没有成员集：不能往里加/移。先 `mm-workspace --create <名字>` "
            "建一个区并 `--select <ws_id>` 切过去，或直接给 `--workspace <ws_id>`")
    row = appdb.require_workspace_owner(conn, ws_id, principal_id, action=action,
                                        store_id=store_id)
    return str(row["ws_id"])


def _request_flow_b(conn, session, ws_id: str, key, store_id: str,
                    title: str | None = None) -> int:
    """流程 B（取景加入·主库无）：**扣一次命令配额 + 写 `request(pending)`**，不写成员行。

    D-46 把 spec §9 的"三件套"拆成两段：这条流程只做"扣配额 + 写申请"，成员行留给流程 C
    （审批·抓取在语料提交之后写）。所以这里**没有** `set_member`——先加成员再申请会让
    P4 的"没有新的 `op='add'` 行"直接红。

    查重与扣配额的顺序在 `appdb.create_request` 里（查重先于**配额判定**、配额判定先于
    扣账）：同一个 key 第二次申请返回**同一** `request_id`，且**命中时把 `state` 打出来**
    ——否则用户会一直重复申请、不知道已经在队列里（P8）。

    额度耗尽时 `appdb.create_request` 抛 `UsageError`（**3**）：这是 `mm-ws-add` 从 T-i
    起的**有意行为变更**——在此之前它从不拒绝（额度没人查），现在会。
    """
    task_key = corpus.make_task_key(key.kind, str(key.src_id))
    principal_id = session.principal_id
    row, created = appdb.create_request(
        conn, requested_by=principal_id, ws_id=ws_id, kind=key.kind,
        src_id=str(key.src_id), task_key=task_key, store_id=store_id,
        day=appdb.business_day(), title=title)
    # 审计（T-j）：流程 B 改变的是申请队列（没有语料提交 ⇒ `seq` 为 NULL）；
    # 幂等命中（`created is False`）记 `affected_rows=0`——"命令跑过"不等于"写了一条"。
    # ⚠️ **和流程 A 同一事务**（R4）：`create_request` 不提交（它开的 BEGIN IMMEDIATE
    # 留给调用方），所以审计必须在**唯一那次 commit 之前**——`_audit` 抛时申请行与
    # 配额一起回滚。审计在 commit 之后写，就变成"申请落了、审计没落"的半完成。
    _audit(conn, session, "mm-ws-add", target_kind=key.kind,
           target_src_id=str(key.src_id), seq=None, affected_rows=1 if created else 0,
           note=f"流程 B：request_id={row['id']}（工作区 {ws_id}）")
    conn.commit()
    entity = f"{key.kind}/{key.src_id}"
    if created:
        print(f"已提交申请：request_id={row['id']}（state={row['state']}，工作区 {ws_id}，"
              f"task_key={task_key}）——主库还没有 {entity} 的活行，admin 批准后才入库并"
              "自动加入成员集；本次扣了一次命令配额，**成员集未变**")
    else:
        print(f"同一 key 已有未结申请：request_id={row['id']}（state={row['state']}）——"
              "未重复申请、未重复扣配额，成员集未变")
    return EXIT_OK


def _ws_add_bulk(args: argparse.Namespace) -> int:
    """`mm-ws-add --ids <文件>` / `--from <制品>`：**批量入区**（B-1）。

    ## 三条口径（写死在这里）

    1. **逐条报 + 汇总一行**：一条失败不中止整批（中止等于让前面成功的白跑），也不静默
       跳过（跳过等于撒谎）。**有任一失败 ⇒ 退出码 1**（数据层面的"没全成"，
       不是用法错）；全成 ⇒ 0。
    2. **配额先预检**：主库没有的那些 key 每一条都要扣一次命令配额（现有的逐条扣账
       不变）。预检用 `appdb.command_quota_remaining`，**不够就一条都不写**——
       否则会跑到第 150 条被拒，而前 149 条已经进库了。
    3. **上限** `BULK_MAX`（`_bulk_items` 统一判）。
    """
    from sentidb.identity import EntityKey as _EntityKey

    store = _open_mm_store(args)
    try:
        items = _bulk_items(args, store)
        head = int(store.head)
        path, conn = _open_app_db(args)
        try:
            session = _require_identity(path, conn, store=args.store)
            principal_id = session.principal_id
            admin = appdb.principal_role(conn, principal_id) == "admin"
            store_id = appdb.store_id(args.store)
            ws_id = _member_workspace(args, conn, principal_id, admin=admin,
                                      store_id=store_id, action="把成员写进")
            needs_request = []
            for item in items:
                if str(item[0]) == "follow":
                    continue          # 边不进区；它在循环里会被记成 failed（不中止整批）
                try:
                    if store.get_row(_EntityKey(*item)) is None:
                        needs_request.append(item)
                except Exception:      # noqa: BLE001 - 坏键由循环逐条报，不在预检里炸
                    continue
            remaining = appdb.command_quota_remaining(conn, principal_id)
            if len(needs_request) > remaining:
                raise UsageError(
                    f"配额不够：这一批里有 {len(needs_request)} 条主库没有（每条要扣一次"
                    f"命令配额），而今天只剩 {remaining} 次——**一条都没写**。"
                    "先把清单拆小（或等配额恢复）再跑")
            if args.dry_run:
                print(f"# --dry-run：会给工作区 {ws_id} 加 {len(items)} 条"
                      f"（其中 {len(needs_request)} 条主库没有、会转申请并各扣 1 次配额；"
                      f"今天剩 {remaining} 次）")
                for kind, src in items[:5]:
                    print(f"  · {kind}/{src}")
                if len(items) > 5:
                    print(f"  … 还有 {len(items) - 5} 条")
                print("# 没有写盘（member 行、request 行、配额账、审计都没动）")
                return EXIT_OK

            done: list[tuple[str, str, str]] = []
            for kind, src in items:
                entity = f"{kind}/{src}"
                try:
                    if str(kind) == "follow":
                        # 与单条那条守卫同一语义：`follow` 是**边**，不进工作区。
                        raise UsageError("`follow` 是边，不进工作区（成员集只装实体）")
                    key = _EntityKey(kind, src)
                    if store.get_row(key) is None:
                        code = _request_flow_b(conn, session, ws_id, key, store_id,
                                               title=getattr(args, "title", None))
                        if code != EXIT_OK:
                            done.append(("failed", entity, "转申请失败"))
                            continue
                        done.append(("ok", entity, "主库没有 ⇒ 已转申请（扣 1 次配额）"))
                        continue
                    written = appdb.set_member(conn, ws_id, key.kind, str(key.src_id),
                                               appdb.MEMBER_ADD, at_seq=head,
                                               store_head=head, store_id=store_id)
                    _audit(conn, session, "mm-ws-add", target_kind=key.kind,
                           target_src_id=str(key.src_id), seq=int(head),
                           affected_rows=1 if written else 0,
                           note=f"member op=add（批量；工作区 {ws_id}）")
                    done.append(("ok", entity, "" if written else "已在该区（未写）"))
                except Exception as exc:                      # noqa: BLE001 - 逐条兜住
                    done.append(("failed", entity, f"{type(exc).__name__}: {exc}"))
            conn.commit()
            if args.json:
                ok = sum(1 for state, _k, _d in done if state == "ok")
                failed = sum(1 for state, _k, _d in done if state == "failed")
                _json_out("mm-ws-add", mode="bulk", ws_id=ws_id, total=len(items),
                          ok=ok, failed=failed,
                          items=[{"kind": key.split("/")[0] if "/" in key else "",
                                  "src_id": key.split("/", 1)[1] if "/" in key else key,
                                  "state": state, "detail": detail}
                                 for state, key, detail in done])
                return EXIT_OK if failed == 0 else 1
            _bulk_human(args, "mm-ws-add", items, done)
            return EXIT_OK if not any(state == "failed" for state, _k, _d in done) else 1
        finally:
            conn.close()
    finally:
        store.close()


def _ws_member_bulk(args: argparse.Namespace, op: str) -> int:
    """`mm-ws-remove --ids/--from`：**批量移出**（与批量入区同一套逐条报 + 汇总）。

    移出**不碰配额**（`mm-ws-remove` 本来就不扣：它是反向动作，spec §9 只对"写新内容"
    扣账），所以这里没有预检那一段。
    """
    store = _open_mm_store(args)
    try:
        items = _bulk_items(args, store)
        head = int(store.head)
        path, conn = _open_app_db(args)
        try:
            session = _require_identity(path, conn, store=args.store)
            principal_id = session.principal_id
            admin = appdb.principal_role(conn, principal_id) == "admin"
            store_id = appdb.store_id(args.store)
            ws_id = _member_workspace(args, conn, principal_id, admin=admin,
                                      store_id=store_id, action="把成员移出")
            if args.dry_run:
                print(f"# --dry-run：会从工作区 {ws_id} 移出 {len(items)} 条（不删语料、不扣配额）")
                for kind, src in items[:5]:
                    print(f"  · {kind}/{src}")
                if len(items) > 5:
                    print(f"  … 还有 {len(items) - 5} 条")
                print("# 没有写盘")
                return EXIT_OK
            done: list[tuple[str, str, str]] = []
            for kind, src in items:
                entity = f"{kind}/{src}"
                try:
                    written = appdb.set_member(conn, ws_id, kind, str(src),
                                               appdb.MEMBER_REMOVE, at_seq=head,
                                               store_head=head, store_id=store_id)
                    _audit(conn, session, "mm-ws-remove", target_kind=kind,
                           target_src_id=str(src), seq=int(head),
                           affected_rows=1 if written else 0,
                           note=f"member op=remove（批量；工作区 {ws_id}）")
                    done.append(("ok", entity, "" if written else "本来就不在该区（未写）"))
                except Exception as exc:                      # noqa: BLE001
                    done.append(("failed", entity, f"{type(exc).__name__}: {exc}"))
            conn.commit()
            if args.json:
                failed = sum(1 for state, _k, _d in done if state == "failed")
                _json_out("mm-ws-remove", mode="bulk", ws_id=ws_id, total=len(items),
                          ok=len(items) - failed, failed=failed,
                          items=[{"key": key, "state": state, "detail": detail}
                                 for state, key, detail in done])
                return EXIT_OK if failed == 0 else 1
            _bulk_human(args, "mm-ws-remove", items, done)
            return EXIT_OK if not any(state == "failed" for state, _k, _d in done) else 1
        finally:
            conn.close()
    finally:
        store.close()


def _cmd_mm_ws_add(args: argparse.Namespace) -> int:
    """`mm-ws-add <kind> <src_id> [--workspace WS]`：把一个实体加进区的成员集。

    ## 两条路径（spec §6.2，D-46 的拆分照做）

    * **流程 A｜主库有活行** ⇒ 写 `member(op='add', at_seq=写入时读到的 head)`——**纯改
      映射**：语料零字节变动（P3），**不写申请、不扣配额**；
    * **流程 B｜主库无活行** ⇒ **扣一次命令配额 + 写 `request(pending)`**，**不写成员行**、
      `head` **不变**；返回 `request_id`，审批归 `mm-request --approve`。命中同一 key 的
      未结申请 ⇒ 幂等分支（不扣、不拒）；**额度耗尽 ⇒ 3**（T-i 起的行为变更）。

    顺序钉死（spec §6.2）：**先判"主库有没有" → 再判重 → 再扣配额 → 再插申请**。判重
    先于扣配额是幂等的要求（`config` 把每日额度注入成 1 时，同一 key 第二次申请仍然
    返回同一 id、不报配额不足）；判"主库有没有"先于判重是 P4 的要求（主库后来有了这个
    实体时要走流程 A，而不是永远返回旧申请）。

    ## `at_seq` 只读一次 head（spec §3.2 的取景路径）

    读一次 `store.head` → **同一次里**做守卫判定（`store.get_row`，不推进 head）→ 流程 A
    用它写成员行。取景路径上这个数**清零不动**（命令不提交语料），所以写成 `head ± 1`、
    或复用一条更早的读数，命令都照样退 0——判据钉的是**写出来的那个数**。
    "写之前再读一次 head"是另一条路径（审批，`mm-request`）的形状，不是这里。

    ## 幂等

    流程 A：同一 head 下最后一条 op 已是 `add` ⇒ 不写（`set_member` 返回 `False`），命令
    照样退 0 并说明"未写"。流程 B：`request_open` 的部分唯一索引保证同一 key 只有一条
    未结申请（`appdb.create_request` 先查重）。
    """
    if getattr(args, "ids", None) is not None or getattr(args, "from_result", None) is not None:
        return _ws_add_bulk(args)
    if getattr(args, "kind", None) is None or getattr(args, "src_id", None) is None:
        raise UsageError(
            "要给 kind src_id 两个位置参数（单条），或者走批量 "
            "--ids <文件> / --from <制品>")
    key = _member_entity(args)
    store = _open_mm_store(args)          # 探 --store + 打开语料（head 与"活行"都从这里来）
    try:
        head = store.head
        path, conn = _open_app_db(args)
        try:
            session = _require_identity(path, conn, store=args.store)
            principal_id = session.principal_id
            admin = appdb.principal_role(conn, principal_id) == "admin"
            store_id = appdb.store_id(args.store)
            ws_id = _member_workspace(
                args, conn, principal_id, admin=admin,
                store_id=store_id, action="把成员写进")
            if store.get_row(key) is None:
                # 实体不在库里 ⇒ 流程 B（转申请）。`--json` 时**这也是一个结果**：
                # `mode="request"` 说清"没有加入、而是转成了申请"，别让它看起来像加入成功。
                flow_code = _request_flow_b(conn, session, ws_id, key, store_id,
                                            title=getattr(args, "title", None))
                if args.json and flow_code == EXIT_OK:
                    _json_out("mm-ws-add", mode="request", outcome="ok", ws_id=ws_id,
                              kind=str(key.kind), src_id=str(key.src_id), changed=False)
                return flow_code
            written = appdb.set_member(conn, ws_id, key.kind, str(key.src_id),
                                       appdb.MEMBER_ADD, at_seq=head, store_head=head,
                                       store_id=store_id)
            # 审计（T-j）：**每次调用都记一条**（幂等未命中记 `affected_rows=0`）——
            # 与 `--share` / 流程 B / `mm-corpus-delete` 的口径一致：审计记"操作发生了"，
            # 不记"这次有没有改到行"。`seq` = 这次写完成后的语料 head（取景路径不提交语料）。
            _audit(conn, session, "mm-ws-add", target_kind=key.kind,
                   target_src_id=str(key.src_id), seq=int(head),
                   affected_rows=1 if written else 0,
                   note=f"member op=add（工作区 {ws_id}）")
            conn.commit()
        finally:
            conn.close()
    finally:
        store.close()
    entity = f"{key.kind}/{key.src_id}"
    if args.json:
        # 回执不是 `ok: true`：`mode` 说清**发生了什么**（join），`changed` 说清**改没改到**
        # （幂等未命中也是成功，但"没写"与"写了"必须分得开），`at_seq` 是取景锚。
        _json_out("mm-ws-add", mode="join", outcome="ok", ws_id=ws_id,
                  kind=str(key.kind), src_id=str(key.src_id), at_seq=int(head),
                  changed=bool(written), member=entity)
        return EXIT_OK
    if written:
        print(f"已加入工作区 {ws_id}：{entity}（at_seq={head}；主库 head 未变，语料零字节变动）")
    else:
        print(f"{entity} 已在工作区 {ws_id} 的成员集里"
              f"（head={head} 下最后一条 op 已是 add，未写）")
    return EXIT_OK


def _cmd_mm_ws_remove(args: argparse.Namespace) -> int:
    """`mm-ws-remove <kind> <src_id> [--workspace WS]`：从区的成员集移出一个 key。

    **只写成员行，不删语料**（P7）：`at_seq = 写入时读到的 head`、`op='remove'`；主库那一行
    **还在**（"移出取景"不是"删实体"）。

    **"主库有活行"这条守卫不适用**：实体被 admin 合法删掉之后，成员行**保留**（spec §3.3：
    写入守卫不是全称不变量），移出它照常可做——否则那个区里会留下一条永远去不掉的
    成员行。所以本命令只读 head，不读实体。

    **幂等**：同一 head 下最后一条 op 已是 `remove` ⇒ 不写；从没有过成员行的 key ⇒ 也
    不写（没有状态可改）。目标区与权限规则与 `mm-ws-add` 完全一致（仅 owner；主工作区 ⇒ 3）。
    """
    if getattr(args, "ids", None) is not None or getattr(args, "from_result", None) is not None:
        return _ws_member_bulk(args, "remove")
    if getattr(args, "kind", None) is None or getattr(args, "src_id", None) is None:
        raise UsageError(
            "要给 kind src_id 两个位置参数（单条），或者走批量 "
            "--ids <文件> / --from <制品>")
    key = _member_entity(args)
    store = _open_mm_store(args)          # 只要 head（本命令不读实体：删掉的也能移出）
    try:
        head = store.head
        path, conn = _open_app_db(args)
        try:
            session = _require_identity(path, conn, store=args.store)
            principal_id = session.principal_id
            admin = appdb.principal_role(conn, principal_id) == "admin"
            store_id = appdb.store_id(args.store)
            ws_id = _member_workspace(
                args, conn, principal_id, admin=admin,
                store_id=store_id, action="把成员移出")
            written = appdb.set_member(conn, ws_id, key.kind, str(key.src_id),
                                       appdb.MEMBER_REMOVE, at_seq=head, store_head=head,
                                       store_id=store_id)
            # 与 `mm-ws-add` 同一口径：每次调用都留一条（幂等未命中 `affected_rows=0`）。
            _audit(conn, session, "mm-ws-remove", target_kind=key.kind,
                   target_src_id=str(key.src_id), seq=int(head),
                   affected_rows=1 if written else 0,
                   note=f"member op=remove（工作区 {ws_id}）")
            conn.commit()
        finally:
            conn.close()
    finally:
        store.close()
    entity = f"{key.kind}/{key.src_id}"
    if args.json:
        _json_out("mm-ws-remove", mode="leave", outcome="ok", ws_id=ws_id,
                  kind=str(key.kind), src_id=str(key.src_id), at_seq=int(head),
                  changed=bool(written), member=entity)
        return EXIT_OK
    if written:
        print(f"已移出工作区 {ws_id}：{entity}（at_seq={head}；**只改取景**，主库实体还在）")
    else:
        print(f"{entity} 本来就不在工作区 {ws_id} 的成员集里"
              f"（head={head} 下最后一条 op 已是 remove 或从未加入，未写）")
    return EXIT_OK


# ---- 线 6：`mm-request`（申请：查 / 撤回 / 审批）----


def _request_admin(conn, principal_id: int, mode: str) -> str:
    """`mm-request --list` / `--approve` / `--reject` 的**仅 admin** 门（D-51 那一格）。

    判定只有一份（`_require_admin`），`--mine` / `--cancel` 不走这里：它们只碰
    **申请人自己的**行，user 必须能用。
    """
    return _require_admin(conn, principal_id, command="mm-request", mode=mode)


def _request_day(requested_at: str) -> str:
    """配额账的 `day`：**申请日**（spec §9：字节账也记在申请日，不是抓取日）。"""
    try:
        moment = datetime.fromisoformat(str(requested_at))
    except ValueError:
        moment = None
    return appdb.business_day(moment)


#: 申请人没提供标题时显示的那句。**不许**换成 `src_id`：编号是"哪一条"，
#: 标题是"它是什么"——用编号冒充标题，读者会以为系统知道它是什么。
REQUEST_NO_TITLE = "（申请人未提供标题）"


def _request_title(row) -> str:
    """申请行的标题：申请人写的那句话，或"没提供"。

    语义写在这里：**这是申请人的说法，不是权威标题**。申请的对象往往不在库里
    （那正是申请的原因），库这边没有权威标题可抄；入库之后以库里的为准。
    """
    title = row["title"]
    return REQUEST_NO_TITLE if title is None or not str(title).strip() else str(title)


def _request_lines(conn, rows) -> list[str]:
    """申请列表的表格：`state` 必须在最显眼的位置（用户要知道"在队列里"还是已结案）。"""
    table = []
    for row in rows:
        who = appdb.principal_name(conn, int(row["requested_by"]))
        table.append([
            str(row["id"]), str(row["state"]), str(who or row["requested_by"]),
            f"{row['kind']}/{row['src_id']}",
            _request_title(row), str(row["ws_id"]),
            "" if row["seq"] is None else str(row["seq"]),
            str(row["task_key"]), str(row["requested_at"]),
            "" if row["note"] is None else str(row["note"]),
        ])
    return _table(["id", "state", "who", "key", "title", "ws_id", "seq", "task_key",
                   "requested_at", "note"], table)


def _corpus_fetch_and_ingest(store, key, task_key: str, *,
                             strict_fields: bool = False,
                             ignored_out: list[str] | None = None) -> tuple[int, int]:
    """**抓取 + 入库只有这一份**：`mm-request --approve` 与 `mm-corpus-add/update` 共用。

    返回 `(seq, raw_len)`。异常**原样抛**（`ValueError` 形状/解析、`RuntimeError` 网络、
    `OSError`）——"失败该写成 `request.failed` 还是直接退出"是**调用方**的语义，不由这里
    决定（审批要把 note 落进申请行，语料命令没有申请行）。

    `strict_fields` / `ignored_out` 原样转给 `corpus.ingest_raw`：默认档**忽略未登记的
    平台字段但点名**（清单写进 `ignored_out`，调用方负责打进输出——**不许静默**）；
    `strict_fields=True` 恢复拒绝（`--strict-fields`）。

    模型按**库记录的那个**建（`_mm_corpus_embedding`）；不可向量化的 kind（`user`）不建
    模型——那会把 bge 的权重平白加载一遍。
    """
    embedding = _mm_corpus_embedding(store) if key.has_vector else None
    raw = corpus._fetch_raw(task_key)
    seq = corpus.ingest_raw(store, key.kind, str(key.src_id), raw, embedding=embedding,
                            strict_fields=strict_fields, ignored_out=ignored_out)
    return int(seq), len(raw)


def _ignored_fields_notice(ignored: list[str], *, strict_hint: bool) -> str | None:
    """「忽略了这些没登记的平台字段」那句话的**唯一一份**（语料命令与审批共用）。

    返回 `None` = 没什么可说的（一个都没忽略）。**不许**把这条路写成静默：
    默认档之所以能"忽略"，前提正是"点名"这件事一定发生（`spec §1.3`）。

    `strict_hint` 只在有 `--strict-fields` 的语料命令上为真——审批没有那个参数，
    在它的输出里提一个不存在的开关会把下一个动作指错。
    """
    if not ignored:
        return None
    hint = "（已入库；它们不落列。要拒绝请加 --strict-fields）" if strict_hint else \
        "（已入库；它们不落列）"
    return f"忽略了这些没登记的平台字段：{', '.join(ignored)}{hint}"


def _record_fetch_bytes(conn, principal_id: int, day: str, raw_len: int) -> None:
    """抓取完成后的**字节账回填**：单独一次 `app.db` 提交（只入账、不拒绝）。

    与审批路径的 `_persist_ingest_progress` 走**同一个**记账 helper（`appdb._record_bytes`），
    差别在事务边界：审批那次提交要和 `approved + seq` 一起落（一笔），`mm-corpus-*` 没有
    申请可写，就是单独这一笔。

    ⚠️ **跨库不可原子**：语料那一次提交已经发生（`ingest_raw` 提交过），这一笔若失败
    （`app.db` 被锁 / 盘满），语料里有这条实体、字节账里没有它——照实留着，重跑来一次
    会再记一次字节（只入账、不拒绝，重复记不改变任何拒绝判定）。
    """
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN IMMEDIATE")
    try:
        appdb._record_bytes(conn, principal_id, day, int(raw_len))
        if started:
            conn.commit()
    except BaseException:
        if started:
            conn.rollback()
        raise


def _persist_ingest_progress(conn, request_row, *, seq: int, raw_len: int) -> None:
    """R1：语料提交之后**立刻**把 `approved + seq` 与字节账落进 `app.db`（单独一次提交）。

    两阶段提交的全部意义就是让中间态可恢复：`seq` 要是只在最后的 `done` 里落盘，那么
    "语料已提交、成员行还没写"这个真实崩溃窗口里 `request.seq` 永远是 NULL，重入时会被
    当成"主库本来就有这个实体"（P9 分支）——既不再抓、也不补字节账，还破坏了
    `finish_request` 的「`seq=None` ⇔ 没为它提交过语料」不变式。

    落的是 `REQUEST_APPROVED`（**不是** `done`）：成员行还没写，申请仍然是未结的，
    重入时 `recorded` 分支只补成员行并把状态收成 `done`。

    **残留窗口照实写**：语料提交与这次 `app.db` 提交之间仍是两个库、不可原子；崩在
    那一瞬间时 `seq` 仍会丢，重入会走 P9 分支（实体已在主库）。缩小窗口不等于关闭它。
    """
    rid = int(request_row["id"])
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN IMMEDIATE")
    try:
        appdb.set_request(conn, rid, state=appdb.REQUEST_APPROVED, seq=int(seq))
        # 字节账**只入账、不拒绝**（spec §9）：拒绝点在转申请那一刻，那时字节数还不知道。
        appdb._record_bytes(conn, int(request_row["requested_by"]),
                            _request_day(str(request_row["requested_at"])), int(raw_len))
        hook = appdb._after_ingest_progress   # 只给判据用；生产路径恒 None
        if hook is not None:
            hook()
        if started:
            conn.commit()
    except BaseException:
        if started:
            conn.rollback()
        raise


def _audit_approve_failure(conn, session, request_row, *, seq: int | None,
                           reason: str) -> None:
    """R15：**语料已提交**（`request.seq` 非 None）的审批失败也写一条 audit。

    为什么必须写：`request` 行会随**申请人账号**被删而删除，而 `audit` 是唯一留 `who`
    快照的表。失败分支里"语料已经入库、成员行/状态没落"仍然是**造出了语料**——不记，
    申请人一删，那批语料就又没有任何可信记录（正是 R9 要防的洞）。

    `affected_rows=0`：成员行没有落。`seq=request.seq`（那一次提交号）。

    **`seq is None` ⇒ 本函数不写**：抓取就失败的那一格没有造出任何语料。
    ⚠️ T-21/T-27 起，**那一格、`--reject`、`--cancel` 各有自己的审计行**
    （`seq` 为 NULL + `outcome` 是 `failed` / `rejected`）——所以"提交级审计"与
    "动作没做成"靠**两列一起**分得开，而不是靠"那种情况不写行"。本函数仍然只管
    "语料已提交"的那一格。
    """
    if seq is None or int(seq) < 1:
        # `seq=0` / 负数 / 悬空值不是**合法提交号**（`seq=0` 只留给迁移基线）：那种行
        # 没有"语料已经提交"这个事实，不该冒充提交级审计（备份/还原/手工 SQL 的 fail-closed）。
        return
    rid = int(request_row["id"])
    applicant_id = int(request_row["requested_by"])
    applicant = appdb.principal_name(conn, applicant_id) or f"id={applicant_id}"
    _audit(conn, session, "mm-request --approve",
           target_kind=str(request_row["kind"]),
           target_src_id=str(request_row["src_id"]), seq=int(seq), affected_rows=0,
           note=(f"request_id={rid} 申请人={applicant}；审批失败于**语料提交之后**："
                 f"语料已入库但成员行/状态没落（{reason}）"))


def _join_member_and_finish(conn, session, request_row, key, head: int, *,
                            seq: int | None, store_id: str) -> int:
    """流程 C 的最后一段：**成员行 + `request.state/seq` 同一个事务**（D-46 的 C 段）。

    `at_seq = head`（**提交之后**读到的那个 head）：spec §3.2 的审批路径没有锁 ⇒ 审批
    期间可能插进别人的提交，所以判据是 `at_seq >= request.seq`，不是等号。把 `head`
    同时当 `store_head` 传给 `set_member`：同一个数既满足 `at_seq >= seq`，又满足它自己
    "`at_seq ≤ store_head`"的强制（D-57 的复核结论：流程 C **不拿 `request.seq` 当
    `at_seq`**，否则 head 前进时会写出比 seq 更小的成员行）。

    `seq=None` 是"主库已有 ⇒ 直接加入"那一条：**不提交语料**，`request.seq` 保持 NULL。
    抓取路径是**两次 app.db 提交**：`_persist_ingest_progress` 先落
    `approved + seq + used_bytes`；本函数只落 `done + member`。所以成员行写失败时
    回滚的是**这一笔**（`done` 与成员行），`seq` 与字节账**保留**（前一笔已提交）——
    重跑 `mm-ws-add` 走流程 A 直接把成员补上，不丢数据，也不重复记字节。

    写入成员行失败（例如每区 key 数上限）时整段回滚，再把申请置 `failed`——不留半条
    成员行，也不把 `done` 留在一个没加入成员的申请上。

    ## 审计（R9）：`--approve` 是**唯一"admin 替别人造语料"的动作**

    `request` 行会随**申请人账号**被删而一并删除（spec §2），而 `audit` 是唯一"删账号仍
    保留 `who` 快照"的表 ⇒ 不在这里记，申请人被删之后那批语料就**没有任何可信记录说它
    是谁造的**。所以本函数在**同一笔事务**（`done + member`）里写一条
    `cmd="mm-request --approve"` 的审计：`who` = 执行者 admin 的会话快照，
    `seq = request.seq`（P9 的"主库已有"那格是 NULL），`affected_rows=1`（成员行），
    `note` 写清申请人 + request id。成员行写失败回滚时**不**写审计（那一笔整个没落）。
    """
    rid = int(request_row["id"])
    admin_id = session.principal_id
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN IMMEDIATE")
    try:
        appdb.finish_request(conn, rid, admin_id, seq=seq)
        appdb.set_member(conn, str(request_row["ws_id"]), str(request_row["kind"]),
                         str(request_row["src_id"]), appdb.MEMBER_ADD,
                         at_seq=head, store_head=head, store_id=store_id)
        applicant_id = int(request_row["requested_by"])
        applicant = appdb.principal_name(conn, applicant_id) or f"id={applicant_id}"
        _audit(conn, session, "mm-request --approve",
               target_kind=str(request_row["kind"]),
               target_src_id=str(request_row["src_id"]), seq=seq, affected_rows=1,
               note=f"request_id={rid} 申请人={applicant}（流程 C）")
        if started:
            conn.commit()
    except appdb.UsageError as exc:
        if not started:
            raise                                  # 调用方的事务，本函数不替它回滚
        conn.rollback()
        # R15：语料已提交（seq 非 None）时，失败也要留下 provenance；抓取就没提交的
        # 那一格（seq=None）不写（只是状态迁移）。
        _audit_approve_failure(conn, session, request_row, seq=seq,
                               reason=f"写入成员行失败：{exc}")
        appdb.fail_request(conn, rid, admin_id, note=f"写入成员行失败：{exc}")
        conn.commit()
        print(f"申请 {rid} 置 failed：{exc}", file=sys.stderr)
        return EXIT_ERROR
    except BaseException:
        if started:
            conn.rollback()
        raise
    workspace = str(request_row["ws_id"])
    entity = f"{request_row['kind']}/{request_row['src_id']}"
    if seq is None:
        print(f"申请 {rid} 已批准：主库已有 {entity} 的活行，**未抓取**；"
              f"已加入工作区 {workspace}（at_seq={head}；request.seq 保持 NULL）")
    else:
        print(f"申请 {rid} 已批准：{entity} 已入库（seq={seq}），"
              f"并加入工作区 {workspace}（at_seq={head} >= seq）")
    return EXIT_OK


def _approve_request(args: argparse.Namespace, conn, session, store_id: str,
                     request_id: int) -> int:
    """流程 C（admin `--approve`）：区还在？→ 主库已有？→ 抓取入库 → 提交后写成员行。

    四步顺序（spec §7，重入顺序见 D-58 ③）：

    1. **区不在了** ⇒ `rejected` + `note`，**不抓取**（悬空申请不能变成一次抓取）；
    2. **`seq` 已有**（上一次审批的 `approved` 中间态）⇒ **可续跑**：不重新抓取、不再
       扣配额，只补写成员行并置 `done`；`seq` 必须 `1 ≤ seq ≤ head`，否则 fail-closed；
    3. **主库已有该实体**（且 `seq` 为 NULL）⇒ 直接 `done` + 自动加入（**不抓取**，P9），
       `seq` 保持 NULL；
    4. 否则 `approved` → `_corpus_fetch_and_ingest`（`_fetch_raw` + `ingest_raw` 提交，
       **行与向量同一个提交点**；`mm-corpus-add` / `mm-corpus-update` 走的是同一个函数）
       → **立刻**单独提交
       `approved + seq + 字节账`（R1：让 `recorded` 分支成为真实崩溃后的续跑路径）→
       **提交之后再读** head → 写成员行 + `done`（同一个事务）。

    **`seq < 1` 或 `seq > head` 是 fail-closed 的两格**（D-57 的复核项 + R2）：命令不会
    产生这两种状态（`seq` 只由本次提交产生，且 ≥ 1），但重建 / 还原 / 手工 SQL 会。
    这时拿 `seq` 硬写会写出 `at_seq < request.seq` 的成员行、或者被 `set_member` 拒成
    `ValueError`；本函数选择 `failed` + `note`，**不写成员行**。

    **失败文案按 head 判断**（R3）：`put_row` 先提交、再动派生索引；索引阶段抛的时候
    语料**已经提交**，不许说"零字节变动"——`head` 前进了就报"语料已提交，索引阶段
    失败，需要重建/重试"。

    重复 `--approve` 一条 `done` 申请 ⇒ **不重复抓取、不重复入库、不重复写成员行**，
    只把状态打出来。
    """
    request_row = appdb.require_request(conn, request_id, store_id=store_id)
    admin_id = session.principal_id
    state = str(request_row["state"])
    if state == appdb.REQUEST_DONE:
        print(f"申请 {request_id} 已是 done（seq={request_row['seq']}）："
              "不重复抓取、不重复入库、不重复写成员行")
        return EXIT_OK
    if state not in appdb.REQUEST_OPEN_STATES:
        raise UsageError(
            f"申请 {request_id} 已经结案（state={state}）：只有 pending / approved 能审批"
            f"（`--mine` / `--list` 能看到它的状态；要重来请对同一 key 重新申请）")
    workspace = str(request_row["ws_id"])
    if appdb.workspace_row(conn, workspace, store_id=store_id) is None:
        note = appdb.WORKSPACE_DELETED_NOTE
        if request_row["note"]:
            note = f"{request_row['note']}；{note}"
        # R15：若这条申请已经有 `seq`（语料提交过），工作区没了也不能抹掉 provenance。
        _audit_approve_failure(conn, session, request_row,
                               seq=request_row["seq"], reason="工作区不存在")
        appdb.reject_request(conn, request_id, admin_id, note=note)
        conn.commit()
        print(f"申请 {request_id} 已置 rejected：工作区 {workspace} 不存在，**未抓取**")
        return EXIT_OK

    from sentidb.identity import EntityKey
    key = EntityKey(str(request_row["kind"]), str(request_row["src_id"]))
    store = _open_mm_store(args)
    try:
        head = int(store.head)
        recorded = request_row["seq"]
        if recorded is not None:
            recorded = int(recorded)
            # approved 是可续跑中间态：语料那一次提交已经发生过，不再抓、不再扣配额。
            # R2：`seq` 必须是**合法提交号**（≥ 1 且 ≤ head）；0 / 负数也让它们 fail-closed，
            # 否则会被写成成员行的 `at_seq=0/-1`（`set_member` 只拒负数之外的越界）。
            if recorded < 1 or recorded > head:
                note = (f"request.seq={recorded} 不是合法提交号（必须 1 ≤ seq ≤ 当前 "
                        f"head={head}；重建 / 还原 / 手工造的状态）：不能写成员行，按失败结案")
                appdb.fail_request(conn, request_id, admin_id, note=note)
                conn.commit()
                print(f"申请 {request_id} 置 failed：{note}", file=sys.stderr)
                return EXIT_ERROR
            if store.get_row(key) is None:
                note = (f"request.seq={recorded} 指向的实体不在主库（墓碑或重建）："
                        "不写成员行，按失败结案")
                _audit_approve_failure(conn, session, request_row, seq=recorded,
                                       reason="request.seq 指向的实体不在主库")
                appdb.fail_request(conn, request_id, admin_id, note=note)
                conn.commit()
                print(f"申请 {request_id} 置 failed：{note}", file=sys.stderr)
                return EXIT_ERROR
            return _join_member_and_finish(conn, session, request_row, key, head,
                                           seq=recorded, store_id=store_id)
        if store.get_row(key) is not None:
            # P9：主库已有（且 request.seq 为 NULL ⇒ 没有为它提交过语料）⇒ 不再抓取。
            return _join_member_and_finish(conn, session, request_row, key, head,
                                           seq=None, store_id=store_id)
        # 先落 approved 这个**可续跑中间态**，再跨库抓取：抓取中途崩掉时重入能接着做。
        appdb.approve_request(conn, request_id, admin_id)
        conn.commit()
        head_before = head
        # 未登记的平台字段：审批路径与语料命令**同一份默认档**（忽略但点名）。
        ignored: list[str] = []
        try:
            # 抓取 + 入库**只有一份实现**（`_corpus_fetch_and_ingest`）：`mm-corpus-add` /
            # `mm-corpus-update` 走的是同一个函数，不是抄一遍。
            seq, raw_len = _corpus_fetch_and_ingest(
                store, key, str(request_row["task_key"]), ignored_out=ignored)
        except (ValueError, RuntimeError, OSError) as exc:
            # 文案**只有一份**（`_corpus_ingest_failure_note`）：语料命令失败时用的是同一句。
            note, suffix = _corpus_ingest_failure_note(
                exc, head_before=head_before, head_after=int(store.head))
            appdb.fail_request(conn, request_id, admin_id, note=note)
            # T-21：抓取就失败的那一格**也留痕**。`seq=None` + `outcome='failed'` 说清
            # "一粒语料都没有造出来"——不是 R15 那种"提交级审计"，两列一起看就分得开。
            _audit(conn, session, "mm-request --approve",
                   target_kind=str(request_row["kind"]),
                   target_src_id=str(request_row["src_id"]), seq=None,
                   affected_rows=0,
                   note=(f"request_id={request_id} 申请人="
                         f"{appdb.principal_name(conn, int(request_row['requested_by'])) or request_row['requested_by']}"
                         f"；抓取/写入失败：{note}"),
                   outcome=appdb.AUDIT_FAILED)
            conn.commit()
            print(f"申请 {request_id} 置 failed：{note}{suffix}", file=sys.stderr)
            return EXIT_ERROR
        # **不许静默**：默认档忽略了哪些字段，必须在审批的输出里点名（审批没有
        # `--strict-fields`，所以那句提示不带那个开关）。
        notice = _ignored_fields_notice(ignored, strict_hint=False)
        if notice is not None:
            print(notice)
        # R1：ingest 提交之后**立刻**单独提交 `approved + seq` 与字节账。这样"语料已提交、
        # join 前崩"的重入会走上面的 recorded 分支，而不是被误判成"主库本来就有"。
        _persist_ingest_progress(conn, request_row, seq=int(seq), raw_len=raw_len)
        hook = corpus._after_request_ingest      # 只给判据用；生产路径恒 None
        if hook is not None:
            hook(store)
        head = int(store.head)          # **提交之后**再读一次（D-57）
        return _join_member_and_finish(conn, session, request_row, key, head,
                                       seq=int(seq), store_id=store_id)
    finally:
        store.close()


def _reject_request(args: argparse.Namespace, conn, session, store_id: str,
                    request_id: int, note: str | None) -> int:
    """admin `--reject`：`pending` / `approved` ⇒ `rejected` + `note`。**配额不退**。

    spec §9 把 `used_cmds` 记成"转申请那一刻 +1、记申请日"；拒绝是**审批结果**，不是
    "这次申请没发生"。`--cancel` 更是明写不退（spec §7："命令已经发生过"）——两条终结态
    用同一条语义，否则"撤回后重新申请"与"被拒后重新申请"会有两套账。
    """
    request_row = appdb.require_request(conn, request_id, store_id=store_id)
    state = str(request_row["state"])
    if state not in appdb.REQUEST_OPEN_STATES:
        raise UsageError(
            f"申请 {request_id} 已经结案（state={state}）：只有 pending / approved 能拒绝")
    appdb.reject_request(conn, request_id, session.principal_id, note=note)
    # T-27：驳回是**治理动作**，要留痕。`outcome='rejected'` 是"业务结果是否定"，与
    # `failed`（试过但没做成）不同：驳回本身是**做成了**的一次审批。
    _audit(conn, session, "mm-request --reject",
           target_kind=str(request_row["kind"]), target_src_id=str(request_row["src_id"]),
           affected_rows=0,
           note=(f"request_id={request_id} state {state} → rejected"
                 + (f"；note={note}" if note else "")),
           outcome=appdb.AUDIT_REJECTED)
    conn.commit()
    suffix = f"，note={note}" if note else ""
    if args.json:
        _json_out("mm-request", mode="reject", outcome="rejected",
                  request_id=int(request_id), state="rejected",
                  kind=str(request_row["kind"]), src_id=str(request_row["src_id"]),
                  note=note)
        return EXIT_OK
    print(f"已拒绝申请：request_id={request_id}（state=rejected{suffix}）；"
          "used_cmds 不退（配额记的是命令消耗，申请已经发生过）")
    return EXIT_OK


def _request_record(row) -> dict:
    """`request` 的一行 → JSON 对象（**字段名照表**，不做二次解释）。

    管理页要的是"这条申请现在是什么状态、哪个实体、谁批的、为什么废"——这些都已经是
    `request` 表的列，所以这里**不重新命名、不派生**：派生字段迟早与表分叉，而"两个名字
    指同一个事实"正是这一批要消灭的东西。
    """
    out: dict = {}
    for key in row.keys():
        value = row[key]
        out[str(key)] = None if value is None else (
            int(value) if isinstance(value, int) and not isinstance(value, bool) else str(value))
    return out


def _request_id_list(path: str) -> list[int]:
    """`--ids` 文件里的一批 **request id**（每行一个整数；`#` 注释与空行跳过）。"""
    from pathlib import Path as _Path

    target = _Path(str(path))
    if not target.is_file():
        raise UsageError(f"`--ids` 指的文件不存在：{target}")
    ids: list[int] = []
    for number, line in enumerate(target.read_text(encoding="utf-8").splitlines(), 1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if not text.isdigit():
            raise UsageError(f"{target}:{number} 不是申请号：`{text}`（每行一个整数 id）")
        ids.append(int(text))
    return ids


def _approve_bulk(args: argparse.Namespace, conn, session, store_id: str) -> int:
    """**批量审批**（B-3）：逐条走 `_approve_request`（同一个实现，不抄一份），
    逐条报结果 + 汇总一行；**有任一失败 ⇒ 退出码 1**（一条失败不中止整批）。

    配额口径不变：**审批不扣配额**（配额在转申请那一刻已经扣过），所以这里没有预检。
    `--all-pending` 取当前库 `pending` / `approved` 的全部申请（后者是**可续跑中间态**，
    重入是安全的）。
    """
    _request_admin(conn, session.principal_id, "--approve")
    if args.all_pending:
        if args.ids is not None:
            raise UsageError("`--all-pending` 与 `--ids` 不能同时给：一个是全部、一个是清单")
        ids = [int(row["id"]) for row in appdb.list_requests(conn, store_id=store_id)
               if str(row["state"]) in appdb.REQUEST_OPEN_STATES]
        source = "全部待批"
    else:
        ids = _request_id_list(args.ids)
        source = f"清单 {args.ids}"
    if not ids:
        print("# 没有要审批的申请（0 条）")
        return EXIT_OK
    if len(ids) > BULK_MAX:
        raise UsageError(
            f"一次最多 {BULK_MAX} 条（这一批 {len(ids)} 条）：分批跑")
    if args.dry_run:
        print(f"# --dry-run：会审批 {len(ids)} 条申请（{source}）：{ids[:5]}"
              + (" …" if len(ids) > 5 else ""))
        print("# 没有抓取、没有写 member / request、没有写审计（审批**不扣配额**）")
        return EXIT_OK
    done: list[tuple[str, str, str]] = []
    for request_id in ids:
        label = f"request {request_id}"
        try:
            if args.json:
                # --json 的契约是 **stdout 只有一份 JSON**：逐条那几句人读要吞掉，
                # 否则管理页/脚本拿到的是"人话 + JSON"的混合体（解析必挂）。
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    code = _approve_request(args, conn, session, store_id, request_id)
            else:
                code = _approve_request(args, conn, session, store_id, request_id)
        except Exception as exc:                          # noqa: BLE001 - 逐条兜住
            done.append(("failed", label, f"{type(exc).__name__}: {exc}"))
            continue
        done.append(("ok" if code == EXIT_OK else "failed", label,
                     "" if code == EXIT_OK else "失败原因见上面那几行"))
    if args.json:
        failed = sum(1 for state, _k, _d in done if state == "failed")
        _json_out("mm-request", mode="approve-bulk", total=len(ids),
                  ok=len(ids) - failed, failed=failed,
                  items=[{"request_id": int(key.split()[1]), "state": state,
                          "detail": detail} for state, key, detail in done])
        return EXIT_OK if failed == 0 else 1
    _bulk_human(args, "mm-request --approve", ids, done)
    return EXIT_OK if not any(state == "failed" for state, _k, _d in done) else 1


def _cmd_mm_request(args: argparse.Namespace) -> int:
    """`mm-request` 的五个模式（spec §6.2）：`--mine` / `--cancel` / `--list` /
    `--approve` / `--reject`。

    **没有 `--add`**：流程 A/B 的分派是 `mm-ws-add` 的职责（spec §6.2 的分叉图就是它）。
    同一契约不设第二个入口——两个入口迟早在"命中时打印什么/退几"上漂。

    权限按 spec §6.1 的 `mm-request` 那一行：admin `--list` / `--approve` / `--reject`；
    user `--mine` / `--cancel`（且 `--cancel` 只认**申请人自己**的 `pending`）。非 admin
    跑审批那两格 ⇒ **3**（D-51 的判据落在 `tests/test_request.py`）。

    **配额只在这里的 `--approve` 之外发生**：转申请时（流程 B）扣一次；审批通过不重复扣；
    `--reject` / `--cancel` 都不退（见 `_reject_request` 的 docstring）。
    """
    modes = [name for name, given in (
        ("--mine", bool(args.mine)),
        ("--cancel", args.cancel is not None),
        ("--list", bool(args.list)),
        ("--approve", args.approve is not None),
        ("--reject", args.reject is not None)) if given]
    if not modes:
        raise UsageError(
            "mm-request 需要 --mine / --cancel / --list / --approve / --reject **之一**："
            "--mine 列自己的申请；--cancel <id> 撤回自己的 pending；--list 列当前 store 的"
            "申请（仅 admin）；--approve <id> / --reject <id> [--note] 审批（仅 admin）")
    if len(modes) > 1:
        raise UsageError(
            f"mm-request 的模式只能选一个：收到 {' / '.join(modes)}"
            "（查自己的 / 撤回 / 审批是三件不同的事，一次只做一件）")
    if args.note is not None and args.reject is None:
        raise UsageError("--note 只用于 --reject：它写进被拒申请的那一行，别的模式没有落点")
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=args.store)
        principal_id = session.principal_id
        store_id = appdb.store_id(args.store)
        if args.list:
            _request_admin(conn, principal_id, "--list")
            rows = appdb.list_requests(conn, store_id=store_id)
            if args.json:
                _json_out("mm-request", mode="list", total=len(rows),
                          items=[_request_record(row) for row in rows])
                return EXIT_OK
            for line in _request_lines(conn, rows):
                print(line)
            return EXIT_OK
        if args.mine:
            rows = appdb.list_requests(conn, store_id=store_id,
                                       requested_by=principal_id)
            if args.json:
                _json_out("mm-request", mode="mine", total=len(rows),
                          items=[_request_record(row) for row in rows])
                return EXIT_OK
            for line in _request_lines(conn, rows):
                print(line)
            return EXIT_OK
        if args.all_pending or (args.approve == 0 and args.ids is not None):
            return _approve_bulk(args, conn, session, store_id)
        if args.approve == 0:
            raise UsageError(
                "`--approve` 不带申请号时要配 `--ids <文件>`（每行一个 id）或 `--all-pending`")
        if args.approve is not None:
            _request_admin(conn, principal_id, "--approve")
            if args.json:
                # 人类那几句（"已批准"/"语料已提交…"）在 JSON 模式下**吞掉**：
                # `--json` 的契约是 stdout 只有一份 JSON。
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer):
                    code = _approve_request(args, conn, session, store_id, args.approve)
                row = appdb.require_request(conn, int(args.approve), store_id=store_id)
                state = str(row["state"])
                # **状态 → outcome**：`done` = 做成了；`failed` = 抓取/写入失败；
                # `rejected` = 被驳回。三者与 `audit.outcome` 同一套词，管理页的
                # "审批收件箱"直接读这个字段就能显示正确状态。
                outcome = {"done": "ok", "failed": "failed",
                           "rejected": "rejected"}.get(state, "failed")
                _json_out("mm-request", mode="approve", outcome=outcome,
                          request_id=int(args.approve), state=state,
                          kind=str(row["kind"]), src_id=str(row["src_id"]),
                          seq=None if row["seq"] is None else int(row["seq"]))
                return code
            return _approve_request(args, conn, session, store_id, args.approve)
        if args.reject is not None:
            _request_admin(conn, principal_id, "--reject")
            return _reject_request(args, conn, session, store_id, args.reject,
                                   args.note)
        request_row = appdb.require_request(conn, args.cancel, store_id=store_id)
        if int(request_row["requested_by"]) != principal_id:
            raise UsageError(
                f"只有申请人能撤回申请 {args.cancel}：它是 "
                f"{appdb.principal_name(conn, int(request_row['requested_by'])) or request_row['requested_by']}"
                " 发起的")
        if str(request_row["state"]) != appdb.REQUEST_PENDING:
            raise UsageError(
                f"只有 pending 的申请能撤回：{args.cancel} 现在是 "
                f"{request_row['state']}（approved 由 admin 处置；已结案的要重来请重新申请）")
        appdb.cancel_request(conn, args.cancel)
        # T-27：撤回也留痕（申请人自己做的治理动作，`who` 就是申请人）。
        _audit(conn, session, "mm-request --cancel",
               target_kind=str(request_row["kind"]),
               target_src_id=str(request_row["src_id"]), affected_rows=0,
               note=f"request_id={args.cancel} state pending → cancelled",
               outcome=appdb.AUDIT_REJECTED)
        conn.commit()
        if args.json:
            _json_out("mm-request", mode="cancel", outcome="rejected",
                      request_id=int(args.cancel), state=str(
                          appdb.require_request(conn, args.cancel,
                                                store_id=store_id)["state"]),
                      kind=str(request_row["kind"]), src_id=str(request_row["src_id"]))
            return EXIT_OK
        print(f"已撤回申请：request_id={args.cancel}（state=cancelled；同一 key 可以重新申请；"
              "used_cmds 不退——命令已经发生过）")
        return EXIT_OK
    finally:
        conn.close()


# ---- 线 6：`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`（**语料**，仅 admin）----


def _corpus_ingest_failure_note(exc, *, head_before: int, head_after: int) -> tuple[str, str]:
    """抓取/入库失败的**唯一一份文案**（审批路径与三条语料命令共用）。

    唯一判据是 **`head` 有没有前进**：`put` / `put_row` 都是"先追加投影、再翻提交点、
    最后才动派生索引"⇒ 索引阶段抛的时候语料**已经提交**。那种情形说「语料已提交
    （head N → M），索引阶段失败，需要重建/重试」；`head` 没动才说「语料零字节变动」。

    返回 `(note, suffix)`：`note` 是完整原因（审批要把它写进 `request.note`，语料命令
    直接打 stderr），`suffix` 只在"零字节"那一档非空（审批的 stderr 用它，语料命令照用）。

    ⚠️ 这句话原来只在审批里有一份：语料命令失败时只得到 `main()` 那句「错误：…」，
    "语料已提交、head 前进了"这个事实在语料命令这一侧**看不见**。抽到这里之后两条路
    说的是同一句话——同一份实现，同一份文案。
    """
    if head_after > head_before:
        return (f"抓取/入库失败：{exc}；语料已提交（head {head_before} → {head_after}），"
                f"索引阶段失败，需要重建/重试", "")
    return f"抓取/入库失败：{exc}", "（语料零字节变动）"


def _corpus_write(args: argparse.Namespace, *, mode: str) -> int:
    """`mm-corpus-add` / `mm-corpus-update` 的**同一份实现**（两条只差文案与读数）。

    ## 两段提交（与 `mm-request --approve` 同一个形状、同一份代码）

    1. **语料那一次提交**：`_corpus_fetch_and_ingest` —— 抓取 + `corpus.ingest_raw`
       （行与向量**同一个提交点**）。审批路径调的是**同一个函数**，不是抄一遍。
    2. **`app.db` 那一次提交**：`_record_fetch_bytes` 把 raw 字节记到**执行者**名下
       （`quota` 的 bytes 账，只入账、不拒绝）。

    ⚠️ **跨库不可原子（照实登记）**：第 1 段提交之后、第 2 段提交之前崩掉，语料里有这条
    实体而字节账里没有它。缩小窗口不等于关闭它：两个库、两个提交点，没有跨库事务。
    重跑同一条命令会再记一次字节（只入账、不拒绝，重复记不改变任何拒绝判定）。

    ## 配额口径（spec-4 §7.1 + D-25）

    **不扣命令次数**：`used_cmds` 记的是"转申请那一刻"（唯一拒绝点），而这两条命令没有
    申请。**字节记到执行者名下**：D-25 的"admin 直写不记 user 的账"说的是不记**申请人**
    的账（没有申请人）；抓取确实产生了 raw 字节，所以按 `subject = principal.id` 记到
    执行者名下，仍然走 `appdb._record_bytes` 那一份实现。

    ## 失败

    抓取/解析失败 ⇒ **退出码 1**、一句中文（`_corpus_ingest_failure_note`，与审批路径
    **同一份文案**），**语料零字节变动**——解析在写之前跑完（`parse_raw` 先于 `put`）。
    坏的那一格是**提交之后**的索引阶段：那时语料已经提交，文案按 **head 有没有前进**说
    「语料已提交（head N → M），索引阶段失败，需要重建/重试」，**不许**说"零字节"
    （审批路径早就这么区分，两条路径共用同一个函数，不各写一份）。
    `app.db` 那一段（字节账）失败则语料已提交（见上）。

    ## 未登记的平台字段：默认**忽略但点名**，`--strict-fields` 才拒绝

    平台在演化（实测：知乎新加的 `exposed_medal` 在 4.9 万份录制里 0 命中），而"未知
    字段一律拒绝"的实际效果是**平台每加一个字段、入库就全线挂掉**。所以默认档忽略它们，
    但**必须点名**：`ignored_out` 把清单带回来，本命令打成一句
    「忽略了这些没登记的平台字段：…」（`_ignored_fields_notice` 是那句话的唯一一份）。
    `--strict-fields` 恢复 M6 的拒绝语义。**不许**把点名删掉——"忽略"能成立的前提就是它。

    ## 权限与顺序

    **仅 admin**，且**在开语料库之前**判：`_require_admin` 排在 `_open_mm_store` 之前，
    于是被拒的调用连 `LOCK` 文件都不会建出来（P1 的"什么都没写"读数）。
    """
    key = _member_entity(args)              # follow ⇒ 3；src_id 与成员命令同一套归一
    command = f"mm-corpus-{mode}"
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=args.store)
        principal_id = session.principal_id
        _require_admin(conn, principal_id, command=command)
        store = _open_mm_store(args)
        try:
            existed = store.get_row(key) is not None
            head_before = int(store.head)
            task_key = corpus.make_task_key(key.kind, str(key.src_id))
            # 未登记的平台字段：默认档**忽略但点名**（`--strict-fields` 才拒绝）。
            # 清单由 `_corpus_fetch_and_ingest` 的 `ignored_out` 带回来，下面打成一句话。
            ignored: list[str] = []
            try:
                seq, raw_len = _corpus_fetch_and_ingest(
                    store, key, task_key, strict_fields=args.strict_fields,
                    ignored_out=ignored)
            except (ValueError, RuntimeError, OSError) as exc:
                head_after = int(store.head)
                note, suffix = _corpus_ingest_failure_note(
                    exc, head_before=head_before, head_after=head_after)
                # T-21：**失败也要留痕**。`outcome='failed'` 与 `seq` 是两条独立读数：
                # `seq` 只在"语料真的提交了"（head 前进）时才给号——那时失败的是提交之后
                # 的索引阶段；`seq IS NULL` 才是"一粒语料都没造出来"（R15 的区分）。
                _audit(conn, session, command, target_kind=key.kind,
                       target_src_id=str(key.src_id),
                       seq=(head_after if head_after > head_before else None),
                       affected_rows=0, note=f"失败：{note}{suffix}",
                       outcome=appdb.AUDIT_FAILED)
                conn.commit()
                print(f"{command} 失败：{note}{suffix}", file=sys.stderr)
                return EXIT_ERROR
            # 第二段：语料提交之后**单独**一次 app.db 提交（字节账，只入账不拒绝）。
            _record_fetch_bytes(conn, principal_id, appdb.business_day(), raw_len)
            # 审计（T-j）：`who` 从 session 取（快照名 + principal_id），`seq` 是这次提交
            # 之后的 head；`affected_rows=1` 因为一次 ingest 只落一条实体。
            _audit(conn, session, command, target_kind=key.kind,
                   target_src_id=str(key.src_id), seq=int(seq), affected_rows=1,
                   note=f"raw {raw_len} B（observed_by 若出现只属于 note，self_declared）")
            conn.commit()
        finally:
            store.close()
    finally:
        conn.close()
    entity = f"{key.kind}/{key.src_id}"
    if mode == "add":
        prefix = "" if existed else "主库本来没有它，这是首次入库："
        print(f"{prefix}已抓取入库：{entity}（seq={seq}；head {head_before} → {seq}；"
              f"行与向量同一个提交点；raw {raw_len} B 已记进字节账）")
    else:
        prefix = "" if existed else "主库本来没有它，这次是首次入库（不是新版本）："
        print(f"{prefix}已再观测：{entity}（新版本 seq={seq}；head {head_before} → {seq}；"
              f"**member 一行未动**——查询自动取新版；raw {raw_len} B 已记进字节账）")
    notice = _ignored_fields_notice(ignored, strict_hint=True)
    if notice is not None:
        print(notice)
    return EXIT_OK


def _require_delete_confirmation(key, yes: bool) -> None:
    """spec-4 §1.2 的**二次确认**：不可逆的删除必须被明确确认一次。

    两种形态，**都不许挂住等输入、也都不许抛异常**：

    * 给了 `--yes` ⇒ 直接过（脚本/CI 的形态）；
    * 没给 `--yes` 且 **stdin 不可用作终端** ⇒ **3**（`USAGE`）。读 stdin 会等一个永远
      不会来的回车，把 CI 里的判据卡死——这一格是"不许挂住"这条要求本身；
    * 没给 `--yes` 但 stdin 是 TTY ⇒ 提示打 `yes`，不是 `yes` 就取消（3）。

    ⚠️ **"是 TTY"不等于"能读到一行"**，三种真实形态都会抛穿 `main()`（它有"绝不抛异常"
    的契约），所以逐个堵：

    * **`sys.stdin is None`**（fd 0 在启动时就无效）⇒ 连 `isatty` 都没有 ⇒ 先判 None；
    * **Windows 的 `NUL`**（`subprocess.DEVNULL` / `< NUL`）**`isatty()` 返回 True**（字符
      设备的实测性质）⇒ 会走到 `input()` ⇒ 读到 EOF ⇒ `EOFError`；
    * **真 TTY 上的 Ctrl-D / Ctrl-Z** ⇒ 同样 `EOFError`。

    后两种统一在这里变成"已取消"的 **3**：确认读到 EOF = 没有确认，删除不能发生。
    确认发生在**任何库打开之前**：被取消的删除一个字节都不写（连 `LOCK` 都不建）。
    """
    if yes:
        return
    stream = sys.stdin
    if stream is None or not stream.isatty():
        raise UsageError(
            "mm-corpus-delete 不可逆（墓碑 + 级联，删掉的东西不在任何查询里）：非交互环境"
            "（stdin 不是终端）必须显式给 --yes——这里不会挂住等输入，否则 CI 会被卡死")
    try:
        answer = input(f"要删除语料实体 {key.kind}/{key.src_id} 及其级联（不可逆）吗？"
                       "打 yes 确认：")
    except EOFError:
        # NUL（Windows 上 isatty() 为真）与 TTY 的 Ctrl-D 都落这里：**没有读到确认**。
        raise UsageError(
            "已取消：确认输入读到 EOF（没有打 yes）——一个字节都没写。"
            "非交互环境请显式给 --yes") from None
    if answer.strip() != "yes":
        raise UsageError("已取消：确认词不是 yes（一个字节都没写）")


def _cmd_mm_corpus_add(args: argparse.Namespace) -> int:
    """`mm-corpus-add <kind> <src_id>`：从平台抓取一条实体并入库（**仅 admin**）。

    抓取走 `corpus._fetch_raw`（`task_key` 由 `corpus.make_task_key` 唯一构造），入库走
    `corpus.ingest_raw`（行 + 向量同一个提交点）。两段提交与配额口径见 `_corpus_write`。
    """
    return _corpus_write(args, mode="add")


def _cmd_mm_corpus_update(args: argparse.Namespace) -> int:
    """`mm-corpus-update <kind> <src_id>`：**再观测**一条已入库的实体（**仅 admin**）。

    "改"没有流程（spec §7 末句）：命令只追加一个**新版本**（`seq` 前进），`member` 一行
    不动，查询自动取新版。主库里本来没有它时照常入库，并把这件事在输出里说出来
    （不是新版本）——静默把"首次入库"说成"再观测"会让人以为旧版还在。
    """
    return _corpus_write(args, mode="update")


def _cmd_mm_corpus_delete(args: argparse.Namespace) -> int:
    """`mm-corpus-delete <kind> <src_id> [--yes]`：删一条语料实体（**仅 admin**）。

    ## 删什么、谁来做

    * `user` ⇒ **既有级联** `cascade.delete_user`（K1–K6：他自己的 answers / articles /
      pins / comments、挂在他回答下的别人的评论、follow 出边与入边、**一个提交点**、
      删完自检 `references_to()`）。CLI 只调用这一层，**不自己写删除规则**；
    * 其余 kind ⇒ 引擎的 `store.delete_many`（实体 + 向量 + 关联边，**一个提交点**，
      幂等）。spec-2 §4.2 明写**不许给非 user 的 kind 发明级联**：`answer` 不带走评论，
      但必须把"留下了 N 条评论"说出来（N 用 `cascade.references_to` 数，那是 K6 的同一份
      口径）；`question` / `article` / `pin` / `comment` 只删实体与关联边。

    ## 与工作区的关系

    **`member` 一行都不动**：指向它的成员行**保留**（spec §3.3 的写入守卫不是
    全称不变量——admin 合法删除之后成员行保留、按墓碑不可见）。所以"一条不被任何工作区
    引用的语料行"（D-58 R12 的 `--reject` 留下的那种）也照样能删——本命令不读 `member`。
    `app.db` 上唯一的写入是**这一条审计行**（T-j：`audit` 的写点；`who` 从 session 取，
    不是自报的 `observed_by`）。

    ## 幂等与不可逆

    重复删 = 不重复写墓碑（`delete_many` 对已删的实体返回 0、**不写提交点**，`head` 不变）。
    **两条分支都要说真话**：`user` 那一条走 `cascade.delete_user`，它的批里总有"用户自己"
    这一项（所以"实体合计 ≥ 1"不代表真的删了东西）⇒ 判"本来就没有"看的是**`head` 有没有
    前进 + `rows_deleted`**，那种情形打「语料里没有它的活行」而不是「已删除」。
    不可逆 ⇒ 非交互形态必须给 `--yes`（见 `_require_delete_confirmation`）。
    """
    key = _member_entity(args)
    _require_delete_confirmation(key, bool(args.yes))
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn, store=args.store)
        _require_admin(conn, session.principal_id, command="mm-corpus-delete")
        store = _open_mm_store(args)
        try:
            head_before = int(store.head)
            entity = f"{key.kind}/{key.src_id}"
            if key.kind == "user":
                reading = cascade.delete_user(store, key)
                head_after = int(store.head)
                if head_after == head_before and int(reading["rows_deleted"]) == 0:
                    # `cascade.delete_user` 的批里总有"用户自己"这一项，但对一个**从没入库**
                    # （或已删干净）的用户，`delete_many` 什么都不改、**不写提交点** ⇒
                    # 这里不许说"已删除"：那会让人以为盘上刚才少了一行。
                    print(f"语料里没有用户 {entity} 的活行（幂等：没有写提交点；head 保持 "
                          f"{head_after}）——级联清单：answers 0 / articles 0 / pins 0 / "
                          f"comments 0 / 挂在它回答下的评论 0")
                else:
                    print(
                        f"已删除语料用户 {entity}（K1–K6 级联，**一个提交点**：head "
                        f"{head_before} → {head_after}）：answers {reading['answers']} / "
                        f"articles {reading['articles']} / pins {reading['pins']} / "
                        f"comments {reading['comments']}（另有挂在他回答下的别人的评论 "
                        f"{reading['comments_on_answers']} 条）/ 实体合计 "
                        f"{reading['entities']} 条、行 {reading['rows_deleted']} 条")
                # K6 的自检：**先把结果留下来**，审计写完再判定失败（R2）——
                # 删除已经提交了，审计必须覆盖"已发生的事"，不能因为它不干净就漏记。
                dangling = list(reading["dangling_refs"])
            else:
                dangling = []
                deleted = store.delete_many([multimodel.DeleteOp(key)])
                head_after = int(store.head)
                if deleted and deleted[0]:
                    print(f"已删除语料实体 {entity}（行 {deleted[0]} 条 + 向量 + 关联边，"
                          f"**一个提交点**：head {head_before} → {head_after}）")
                else:
                    print(f"{entity} 本来就不在语料里（幂等：没有再写第二遍墓碑；"
                          f"head 保持 {head_after}）")
                if key.kind == "answer":
                    left = [item for item in cascade.references_to(store, [key])
                            if item[2] == "answer_id"]
                    print(f"留下了 {len(left)} 条评论没有随这条回答删除"
                          "（spec-2 §4.2：answer 不带走评论，73.4% 悬空是平台常态）")
            # 审计（T-j）：spec-4 §1.2 把"一次提交级审计"列为 `mm-corpus-delete` 的必答之一。
            # `affected_rows` 是**真的删掉的行数**（幂等未命中 = 0，不是"命令跑过"就记 1）。
            affected = (int(reading["rows_deleted"]) if key.kind == "user"
                        else (int(deleted[0]) if deleted and deleted[0] else 0))
            note = "K1–K6 级联" if key.kind == "user" else "delete_many（实体+向量+关联边）"
            if dangling:
                note += (f"；K6 自检失败：删完后仍有 {len(dangling)} 条行引用已删实体"
                         f"（删除已提交，审计照记）")
            _audit(conn, session, "mm-corpus-delete", target_kind=key.kind,
                   target_src_id=str(key.src_id), seq=head_after, affected_rows=affected,
                   note=note)
            conn.commit()
            if dangling:
                print(f"K6 自检失败：仍有 {len(dangling)} 条行引用已删实体："
                      f"{dangling[:5]}（删除已提交、审计已记；这是缺陷，不是数据状态）",
                      file=sys.stderr)
                return EXIT_ERROR
            print("（`member` 里指向它的行保留——spec §3.3 的写入守卫不是全称不变量，"
                  "成员行按墓碑不可见；`app.db` 只多了这一条 audit 行）")
            return EXIT_OK
        finally:
            store.close()
    finally:
        conn.close()


# ---- 子项目 1.5：三条「引擎已在、只差接线」的命令 ----
#
# 这三条的引擎方法**早就实现好了**（`snapshot()` / `edge_count()` 那一族读数 /
# `config_get` 与 `config_set`），而 `cli.py` 里一条门面都没有 ⇒ 用户今天碰不到它们。
# 本轮只做**接线**：`multimodel.py` / `appdb.py` 的公开签名与行为一个字不改。


def _cmd_mm_snapshot(args: argparse.Namespace) -> int:
    """`mm-snapshot`：把**当前已提交状态**拷成一个独立、可直接打开的库目录。

    ## 为什么这条命令非有不可

    库是**单进程独占锁**（`DataDirLock`）⇒ 连"停机 `cp -r`"都不安全：拷到一半时
    文件长度与 `commit.json.lengths` 对不上，开库就是 `Corrupt`。而 `snapshot()`
    早就写好了（`os.link` 共享已封存段的 inode、可追加文件按 `lengths` 只拷已提交段、
    `commit.json` **最后**落、`SNAPSHOT.json` 强制 `recover="report"` 禁写、失败不留
    半成品）——缺的只是这条门面。**今天它是唯一的备份手段**。

    ## 顺序是判据：`--out` 的全部检查排在**开库之前**

    开库会跑 `_recover`（缺省 `recover="truncate"`：按提交点截掉孤儿尾巴）。用户
    "只是把 `--out` 指到了一个非空目录"时，不该让源库先被碰一遍——所以非空判据、
    四道"目标与源的关系"闸、以及"目标是文件"那道闸，全部在 `_open_mm_store` **之前**。
    判据用"`--store` 指向一个不存在的目录 + `--out` 非空"钉这个顺序：先报 3，
    不是"store 不存在"的 1。

    ## `--force` 由本命令实现（引擎的安全契约不改）

    引擎的 `snapshot()` **拒绝非空目标**且没有 force 形参——"不许静默覆盖"是它的契约。
    所以 `--force` 在这里落地：四道关系闸全过之后 `rmtree` 目标，再让引擎"新建目录"。
    语义写死：**`--force` = 用这次快照替换那个目录里的一切**；没有 `--force` 时一个
    文件都不删。

    ## 四道关系闸（防的不是误用，是数据全灭）

    * `--out` 与 `--store` 同一目录 ⇒ 3（快照写进自己）；
    * `--out` 是源库的**祖先** ⇒ 3（`--force` 会把源库整个删掉）；
    * `--out` 在源库**内部** ⇒ 3（快照文件会混进源库的提交点视野）；
    * `--out` 存在且**不是目录** ⇒ 3（否则 `mkdir` 抛的 `FileExistsError` 会穿出
      `main()`）。

    ## 在快照上再快照 ⇒ 1

    `snapshot()` 要求复用开库时那把目录锁，而快照由 `SNAPSHOT.json` **强制**
    `recover="report"` 打开（不取锁）⇒ 引擎抛 `RuntimeError`。`main()` 只接
    `ValueError` 族，所以这里**必须**接住并归一成 **1**（"你指的这个库是只读快照"是
    **数据状态**，与 `_require_store_dir` 的"路径不存在"同一档，`D-52 ②`；3 是
    "写法错、重试无用"，而这里换个 `--store` 就能做）。

    ## 只读源库，但**写一条审计**

    `snapshot()` 不写源库任何字节——源库的每个文件在快照前后逐字节相同，这由
    那一族用例（快照前后逐字节相同）钉住。

    但**本命令写审计**：它在 `GOVERNANCE_COMMANDS` 里（`src/sentidb/cli.py:6446-6447`），
    而那个集合的唯一共同点写在 `src/sentidb/cli.py:6445`——**会改动或复制盘上的东西**。
    快照正是"复制盘上已提交的字节"，所以它同时受 admin 门与留痕。

    （早期这一节写的是"本命令不写审计（`D-59 ⑧` 的反面：读命令不写审计，而备份是读）"。
    那句话在 `mm-snapshot` 被收进治理集合之后就过期了：`D-59 ⑧` 管的是**查询**，
    而快照的产物是一个新目录。2026-11-18 实测它确实写了 `cmd=mm-snapshot` 的审计行，
    以实测为准，注释已按此更正。）
    """
    target = Path(args.out).expanduser().resolve()
    source = Path(args.store).expanduser().resolve()
    if target == source:
        raise UsageError(
            f"--out 与 --store 是同一个目录：{target} —— 快照要写进**另一个**目录"
            "（写进自己会得到一个自己套自己的库）")
    if source.is_relative_to(target):
        raise UsageError(
            f"--out 是源库的**祖先目录**：{target} 包含 {source} —— 拒绝（`--force` 会把"
            "源库整个删掉）")
    if target.is_relative_to(source):
        raise UsageError(
            f"--out 在源库**内部**：{target} 在 {source} 里面 —— 拒绝（快照文件会混进"
            "源库的提交点视野，下次开库就不再是任何一笔提交的一致状态）")
    if target.exists() and not target.is_dir():
        raise UsageError(
            f"--out 已存在且不是一个目录：{target} —— 快照要么写进一个新目录，要么写进"
            "一个**空**目录")
    if target.is_dir() and any(target.iterdir()):
        if not args.force:
            raise UsageError(
                f"--out 必须是一个空目录：{target} 里已经有文件 —— 把快照混进一个非空"
                "目录会得到一个「新旧文件混在一起、打不开的库」。确认要替换它，请加 "
                "`--force`（会**先删掉**那个目录里的一切）")
        shutil.rmtree(target)
        print(f"# --force：已清空目标目录 {target}")
    store = _open_mm_store(args)            # 唯一库打开入口（含 --store 存在性检查）
    try:
        try:
            store.snapshot(target)
        except RuntimeError as exc:
            # 引擎那句已经说清了原因（"没有持有目录锁"），这里只补**下一步**。
            raise ValueError(
                f"{exc} —— 下一步：从**正常打开**的源库上做快照；或者直接文件系统"
                "复制一份快照（副本本身就是自洽的库）") from None
        head = int(store.head)
        next_seq = int(store.next_seq)
        kinds = store.kinds()
        live = {kind: store.live_rows(kind) for kind in kinds}
    finally:
        store.close()
    # 两个库身份（`store_id` 按**绝对路径**算）：快照换了路径就换了身份，而
    # `app.db` 的 session 绑的是身份 ⇒ 输出必须说清"这是另一个库"，否则用户拿着
    # 同一个 app.db 去开快照，看到的是一段讲 session 绑定的长错误。
    source_key = appdb.store_id(source)
    target_key = appdb.store_id(target)
    print(f"# 快照完成：{target}")
    print(f"# 源库：{source}（store_id {source_key}）")
    print(f"head：{head}  next_seq：{next_seq}")
    for kind in kinds:
        print(f"活行 {kind}：{live[kind]}")
    print(f"# 快照 store_id：{target_key}（与源库的 {source_key} **不同**——"
          "store_id 按库的绝对路径算）")
    print("# 用它：要么把整个目录放回 --store 的原路径，要么配一个新的 app.db"
          "（`mm-account --init` + `mm-login`）——同一个 app.db 的 session 绑的是"
          "**库身份**，打不开另一个 store_id")
    print(f"# 打开它：MultiModelStore(\"{target}\")"
          "（SNAPSHOT.json 强制 recover=\"report\"，禁写）")
    print("# 快照**不带派生索引**（idx-*.btree 不拷）：读会退化成扫描、答案不变；"
          "要索引就在**副本**上重建（副本里删掉 SNAPSHOT.json 再 rebuild_indexes()，"
          "因为快照自己带标记、打开即禁写）")
    print("# 恢复：把整个目录拷回 --store 的位置即可（快照本身就是自洽的库）")
    return EXIT_OK


def _mm_histogram_shape(histogram) -> str:
    """列直方图**形态**那一格：取值计数 / 等宽分桶（两者互斥，`ColumnHistogram` 构造期
    校验过）。`values` 的键排序按 `str(key)`：同一列里混类型时也能稳定输出（不是"按数值
    排"——那是另一件事，而这一格只是给人看的）。"""
    if histogram.values:
        inner = ", ".join(f"{key}: {value}" for key, value in
                          sorted(histogram.values.items(), key=lambda item: str(item[0])))
        return f"取值 {{{inner}}}"
    return f"分桶 {len(histogram.counts)} 段"


def _mm_histogram_payload(histogram) -> dict:
    """`--json` 里的一张列直方图。`values` 的键转字符串（JSON 对象键只能是字符串）。"""
    return {
        "kind": histogram.kind,
        "column": histogram.column,
        "n_rows": int(histogram.n_rows),
        "n_distinct": int(histogram.n_distinct),
        "integral": bool(histogram.integral),
        "values": {str(key): int(value)
                   for key, value in (histogram.values or {}).items()},
        "edges": [float(edge) for edge in histogram.edges],
        "counts": [int(count) for count in histogram.counts],
    }


def _stale_payload(store, threshold: int) -> dict:
    """陈旧读数（T-26）：**派生读数**，一次扫版本账。

    `--stale N` 的 N 必须是桶边界之一——否则"超过 60 天"落在 30–90 那个桶的中间，
    从分桶算出来的数就**对不上**（而"数对得上"正是这一条的判据）。
    """
    from sentidb import staleness as staleness_module

    if threshold and int(threshold) not in staleness_module.STALE_BUCKETS:
        raise UsageError(
            f"`--stale` 的数字必须是分桶边界之一："
            f"{' / '.join(str(bound) for bound in staleness_module.STALE_BUCKETS)}"
            f"（收到 {threshold}）——别的数字落在桶中间，从分桶算出来的数会对不上")
    reading = staleness_module.live_last_write(store)
    reading["threshold_days"] = int(threshold) if threshold else None
    reading["threshold_count"] = (0 if not threshold
                                  else staleness_module.threshold_count(reading,
                                                                        threshold))
    reading["bucket_labels"] = list(staleness_module.BUCKET_LABELS)
    return reading


def _print_stale(reading: dict) -> None:
    from sentidb import staleness as staleness_module

    threshold = int(reading["threshold_days"] or 0)
    print("# 陈旧（`last_write_at`：最后一次**写进本库**的时间；不是「最后抓取」"
          "——今天两者相等，将来不一定）")
    print(f"# 分桶：{' / '.join(str(bound) for bound in staleness_module.STALE_BUCKETS)} 天")
    total = int(reading["total"])
    for item in reading["buckets"]:
        span = (f"{item['low_days']}–{item['high_days']} 天"
                if item["high_days"] is not None else f"{item['low_days']} 天以上")
        share = 0.0 if not total else 100.0 * item["count"] / total
        print(f"  {item['label']}（{span}）：{item['count']} 条（{share:.1f}%）")
    print(f"# 能算出时间的活行：{total} 条"
          + (f"；{reading['missing_time']} 条在版本账里查不到时间（不动它们）"
             if reading["missing_time"] else ""))
    oldest = reading["oldest"]
    if oldest is not None:
        print(f"# 最久没写的：{oldest['kind']}/{oldest['src_id']}（{oldest['days']} 天）")
    if threshold:
        lines = [f"# `--stale {threshold}`：{reading['threshold_count']} 条（= 下面那些桶的和）"]
        for item in reading["buckets"]:
            if item["low_days"] >= threshold:
                lines.append(f"#   {item['label']}：{item['count']} 条")
        for line in lines:
            print(line)


class _CacheStore:
    """派生缓存键的轻量库代理：只有 `path` 与 `commit_point` 两格（不开库、不取锁）。"""

    __slots__ = ("path", "commit_point")

    def __init__(self, path, point) -> None:
        self.path = path
        self.commit_point = point


def _cache_store(path) -> _CacheStore | None:
    """只读 `commit.json` 造一个代理；读不出来 ⇒ `None`（照旧开库，正常报错）。

    缓存命中只需要「哪个库 + 提交点六格」，而开库要读 schema / 版本账 / 探维
    （真库实测 ~0.27 s）。所以命中这条路上**不打开库**：`commit.json` 是
    `os.replace` 原子换上去的，读到的总是一个完整提交点；真要对不上（或这里
    读不出来）⇒ 代理为 `None`，命令照旧走完整开库那条路，判据一个字不改。
    """
    try:
        point = json.loads((Path(path) / multimodel.COMMIT_MANIFEST)
                           .read_text(encoding="utf-8"))
    except Exception:
        return None
    if (not isinstance(point, dict) or not isinstance(point.get("lengths"), dict)
            or "head" not in point):
        return None
    return _CacheStore(Path(path), point)


def _cmd_mm_stats(args: argparse.Namespace) -> int:
    """`mm-stats`：多模型库的**结构读数一次打全**（`mm-info` 的超集）。

    ## 为什么不是"给 `mm-info` 加几行"

    `mm-info` 只打 8 行（库路径 / `store_id` / `head` / `next_seq` / 各 kind 活行 /
    索引数），而审计点名的 9 个读数——`edge_count` / `node_count` / `vector_rows` /
    `vector_dead_records` / `version_index_size` / `orphan_tail_bytes` /
    `column_statistics` / `committed_at` / `temporality_gaps`——在 `cli.py` 里**全部**
    命中 0。它们**都已经实现好了**，缺的是这条门面。`mm-info` 一个字不改：它的 8 行
    被既有判据钉着（R3 的"空库不多出段文件"），删它就是改既有契约。

    ## 只读：**两个句柄**，各管一半

    * **结构读数**走**正常打开**的句柄：它拿目录锁 ⇒ 有别的进程在写时退 2，而不是
      读一份撕裂的状态（与 `mm-info` 同一档）。
    * **统计采集**（`column_statistics()`）走一个 `recover="report"` 的**只读句柄**。
      采集器 `optimizer.stats.collect_relational` 会逐 kind `all_rows(kind)`，而
      `_rows_of()` 是 `create=not p.exists()` ⇒ 在空库上会懒建 6 个 0 字节的
      `<kind>.rows`（`mm-info` 的 R3 就是这个洞，当时只修了 `live_rows` 那一侧）。
      report 模式的缺段替身 `_AbsentRowSegment` 只回答 0 行、**不建文件**。

    **派生快照命中时不打开任何句柄**：只用 `commit.json`（`os.replace` 原子换）做键，
    原样打印缓存文本后返回；对不上（含读不出来）⇒ 当没有，照旧走上面两个句柄。

    ## `--kind` 只过滤**列直方图**

    结构读数（`head` / 边 / 节点 / 向量 / 版本索引）是**全库**的，不随 `--kind` 裁：
    "这个库有多少条边"与"我只想看 answer 的列分布"是两件事。不认识的 kind ⇒ 3 并列出
    `store.kinds()`（与 `mm-relational` 同一句口径）。

    ## `--commits` 与 `mm-history` 的「入库时间」**同一格式**

    `committed_at(seq)` 原样取自 `commits.log`，展示走**唯一那个**格式化口
    `_fmt_time`（`Asia/Shanghai`，带 `+08:00`）——与 `mm-history` 的表逐字同一套。
    `seq` 从 1 到 `head`，`committed_at(seq) is None` 的号**跳过**（提交点允许空洞）。

    ## `--json` 与默认形态**互斥**（`D-67` 的同一套纪律）

    `--json` ⇒ **只有** JSON（单行、`sort_keys`），`json.loads(stdout)` 整体可解析。
    默认形态 ⇒ 只有人读的读数与 `#` 说明行，**没有**任何 JSON 行。两种形态**共用同一份**
    读数（同一份库跑两次逐字节相同；JSON 里**不放** `analyzed_at`——那是墙钟，
    放进去就让"两次一样"变成假话）。
    """
    cache_argv = vars(args)
    light = _cache_store(args.store)
    if light is not None:
        cached = derived_cache.load(light, "mm-stats", cache_argv)
        if cached is not None:
            sys.stdout.write(cached)
            return EXIT_OK
    store = _open_mm_store(args)
    statistics = None
    stats_job = None
    try:
        library = str(store.path)
        kinds = store.kinds()
        if args.kind is not None and args.kind not in kinds:
            raise UsageError(
                f"--kind {args.kind} 不是这个库的一类：{library} 有的是 "
                f"{' / '.join(kinds)}（缺省 = 跨全部 kind；给了它，列直方图也只列这一个）")
        # **并行采集先派工**（`docs/19` 第 16 项）：子进程的启动税（重新 import numpy +
        # 只读开库，实测 ~0.9 s）与下面这串结构读数（`temporality_gaps` / `node_count` /
        # `live_rows`，实测合计 ~1.8 s）重叠。这一步**只把子进程派出去、不读库**；
        # `stats_job.result()` 才收结果。不可并行（开关 / pytest / 有写事务在飞 / 只有一个
        # kind）⇒ `stats_job is None` ⇒ 下面照旧走 `store.column_statistics()`，输出一个字不差。
        #
        # 判据与下面那段"采集走哪个句柄"同一条：段都在、而且没要 `--stale`（那条读数只装在
        # 只读句柄上）。
        from sentidb.multimodel import ROW_SUFFIX
        stats_on_this_handle = (args.stale is None and all(
            (store.path / f"{kind}{ROW_SUFFIX}").exists() for kind in kinds))
        if stats_on_this_handle:
            stats_job = store.column_statistics_deferred()
        head = int(store.head)
        next_seq = int(store.next_seq)
        live = {kind: store.live_rows(kind) for kind in kinds}
        # 变量名与 `mm-info` 那个**刻意不同**：`mutation_line6_authz.py` 的 A15 锚点
        # 逐字钉的是 `mm-info` 里那句索引求和，同名同形会让那条锚点变成两次命中。
        index_total = sum(len(store.indexed_columns(kind)) for kind in kinds)
        edges = int(store.edge_count())
        nodes = int(store.node_count())
        vector_rows = int(store.vector_rows)
        dead = len(store.vector_dead_records())
        version_index = int(store.version_index_size())
        orphan = int(store.orphan_tail_bytes())
        gaps = tuple(store.temporality_gaps())
        # B-01：`--stale` 原来在 `store.close()` 之后、而且在**写**句柄上跑 ⇒
        # 对每个 kind 调 `all_rows` 会把空段懒建成 0 字节文件（`defects.py:44-49`
        # 专门绕开的就是这个洞）。这里挪到只读句柄上（见下面 `readonly`）。
        stale_reading = None
        commits: list[tuple[int, int]] = []
        for seq in range(1, head + 1):
            at = store.committed_at(seq)
            if at is not None:                 # 提交点允许空洞：号可能跳
                commits.append((seq, int(at)))
        # 采集走哪个句柄，判据只有一条：**这个句柄会不会写盘**。`_rows_of()` 只在
        # `<kind>.rows` 文件不存在时才懒建 0 字节文件（`create=not p.exists()`）；
        # 段都在、而且没要 `--stale`（那条读数只装在只读句柄上）⇒ 这个拿了锁的句柄
        # 与 `recover="report"` 句柄读到的是**同一批字节**、都不写盘，于是可以直接在它
        # 上面采（省掉第二次开库：真库实测 ~1.0 s，读数一格不差）。
        if stats_on_this_handle:
            statistics = (stats_job.result() if stats_job is not None
                          else store.column_statistics())
    finally:
        if stats_job is not None:
            # 派工与收结果之间抛了任何异常（上面那一串读数里任何一个）⇒ 把已经派出去的
            # 子进程收掉。幂等：`result()` 已经关过池时这里是 no-op。
            stats_job.abandon()
        store.close()
    store_key = appdb.store_id(library)

    # 统计采集走**只读句柄**（见 docstring 的"只读：两个句柄"）。
    if statistics is None:
        readonly = _open_mm_store(args, recover="report")
        try:
            statistics = readonly.column_statistics()
            # B-01：陈旧读数在**只读句柄**上算——report 模式不建段、不取锁。
            if args.stale is not None:
                stale_reading = _stale_payload(readonly, args.stale)
        finally:
            readonly.close()
    columns = [histogram for (kind, _column), histogram
               in sorted(statistics.columns.items())
               if args.kind is None or kind == args.kind]

    if args.json:
        payload = {
            "store": library,
            "store_id": store_key,
            "head": head,
            "next_seq": next_seq,
            "kinds": {kind: live[kind] for kind in kinds},
            "indexes": index_total,
            "edges": edges,
            "relation": "follow",
            "nodes": nodes,
            "vector_rows": vector_rows,
            "vector_live": vector_rows - dead,
            "vector_dead": dead,
            "version_index_size": version_index,
            "orphan_tail_bytes": orphan,
            "temporality_gaps": list(gaps),
            # **不给 --stale 时这个键不出现**：mm-stats --json 的旧输出要逐字节不变
            # （加一个恒定存在的键就是改了既有消费者看到的东西）。
            **({} if stale_reading is None else {"stale": stale_reading}),
            "commits": [{"seq": seq, "committed_at": at} for seq, at in commits],
            "statistics": {
                "n_docs": int(statistics.n_docs),
                "n_live": int(statistics.n_live),
                "n_deleted": int(statistics.n_deleted),
                "sources": {str(key): int(value)
                            for key, value in statistics.sources.items()},
                "columns": [_mm_histogram_payload(histogram) for histogram in columns],
            },
        }
        # `--json` ⇒ **只有** JSON（不混表格、不混 `#` 说明行）：`json.loads(stdout)`
        # 必须整体成功，那是脚本唯一的用法。
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")) + "\n"
        sys.stdout.write(text)
        derived_cache.save(store, "mm-stats", cache_argv, text, EXIT_OK)
        return EXIT_OK

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        print(f"库路径：{library}")
        print(f"store_id：{store_key}")
        print(f"head：{head}  next_seq：{next_seq}")
        for kind in kinds:
            print(f"活行 {kind}：{live[kind]}")
        print(f"索引数：{index_total}")
        print(f"实体行：{int(statistics.n_docs)}"
              f"（活 {int(statistics.n_live)} · 删 {int(statistics.n_deleted)}）")
        print(f"边：{edges}（follow）  节点：{nodes}")
        print(f"向量行：{vector_rows}（活 {vector_rows - dead} · 死 {dead}）")
        print(f"版本索引：{version_index} 组  孤儿尾巴：{orphan} 字节")
        if gaps:
            print(f"时态差异：{len(gaps)} 条")
            for gap in gaps:
                print(f"  - {gap}")
        else:
            print("时态差异：无")
        if args.stale is not None:
            _print_stale(stale_reading)
        print(f"列直方图（{len(columns)} 列）：")
        if columns:
            rows = [[histogram.kind, histogram.column, str(histogram.n_rows),
                     str(histogram.n_distinct), _mm_histogram_shape(histogram)]
                    for histogram in columns]
            for line in _table(["kind", "column", "n_rows", "n_distinct", "形态"], rows):
                print(line)
        else:
            print("  （无：这个库里还没有可统计的列）")
        if args.commits:
            print("# 提交时间（seq → 入库时间；与 `mm-history` 的「入库时间」列同一格式）")
            if commits:
                rows = [[str(seq), _fmt_time(at)] for seq, at in commits]
                for line in _table(["seq", "入库时间"], rows):
                    print(line)
            else:
                print(f"# 暂无提交（head={head}）")
        print("# 机器可读形态加 --json（只输出 JSON；与上面的读数同一份）")
    text = buffer.getvalue()
    sys.stdout.write(text)
    derived_cache.save(store, "mm-stats", cache_argv, text, EXIT_OK)
    return EXIT_OK


def _cmd_mm_config(args: argparse.Namespace) -> int:
    """`mm-config`：读写旁路库 `app.db` 的 **5 个阈值**（`config` 表；**仅 admin**）。

    ## 为什么这条命令非有不可

    配额阈值（`quota.cmd.per_day=500` 等）今天**只能手改 `sqlite3`**，而 spec 自己的
    判据 A11 要求"改 `config` ⇒ 立刻反映"。没有写入口，那条判据只能靠手改表来验——
    而"手改表"既不可审计，也不是任何用户能做的事。引擎的两个读口/写口
    （`appdb.config_get` / `appdb.config_set`）早就有了，缺的只是门面。

    ## 5 个键从 `CONFIG_DEFAULTS` **算出来**，不写死

    写死一份清单的后果不是"多打一行"，而是"`seed_config` 加了一个阈值、`--list`
    永远看不见它"。同理，未知键的拒绝消息**列出可用的 5 个**：只说"不认识"的话，
    用户唯一能查的地方是源码。

    ## 三个 3（都是"重试无用"）

    * `--list` 与 `--set` **恰好给一个**（都不给就没有动作，都给时"先做哪个"是猜的）；
    * 未知键 / 值不是十进制整数 / 值越界（`0 .. 2**63-1`，与 `appdb.config_int` 的
      读侧同一区间——写进一个读侧必炸的值，等于给下一次命令埋一颗雷）；
    * **非 admin**（`--list` 与 `--set` 都拦）。判定用 `_require_admin`：它查的是
      **库里的 role**，不是 session——降级要立刻生效。

    ## 一次提交：审计与阈值**要么都落、要么都不落**

    `_audit` 只 INSERT、**不提交**；紧接着 `appdb.config_set` 的 `with conn:` 会把
    这一笔挂起的 INSERT 一并提交。所以"阈值被改了但没记审计"不可能发生（反过来
    "审计说改了但没改"也不可能）。这依赖 `config_set` 自己提交这一事实——它的
    docstring 写明了，与 `ensure_schema` 的同类警告是同一件事。

    ## 只读的 `--list`

    `--list` 不写审计、不 `commit`（读命令不写审计，`D-59 ⑧`）。`_open_app_db` 会
    `ensure_schema`（幂等建表 + 播种缺省值）——那是"打开一个 `app.db`"的既有动作，
    不是本命令的写点。
    """
    has_list = bool(args.list)
    has_set = args.set is not None
    if has_list == has_set:
        raise UsageError(
            "`--list`（看 5 个阈值）与 `--set KEY VALUE`（改一个）**恰好给一个**："
            "都不给就没有动作，两个都给时「先做哪个」是猜的")
    path, conn = _open_app_db(args)
    try:
        session = _require_identity(path, conn)
        _require_admin(conn, session.principal_id, command="mm-config",
                       mode="--list" if has_list else "--set")
        if has_list:
            if args.json:
                _json_out("mm-config", mode="list",
                          values={key: appdb.config_get(conn, key)
                                  for key in appdb.CONFIG_DEFAULTS},
                          defaults=dict(appdb.CONFIG_DEFAULTS))
                return EXIT_OK
            for key in appdb.CONFIG_DEFAULTS:
                value = appdb.config_get(conn, key)
                print(f"{key}  {value if value is not None else '—'}")
            print(f"# 共 {len(appdb.CONFIG_DEFAULTS)} 个键（`config` 表；"
                  "只读，不写审计）")
            return EXIT_OK
        key, raw = args.set
        if key not in appdb.CONFIG_DEFAULTS:
            raise UsageError(
                f"不认识的键：{key} —— `config` 表里只有这 "
                f"{len(appdb.CONFIG_DEFAULTS)} 个："
                f"{' / '.join(appdb.CONFIG_DEFAULTS)}")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise UsageError(
                f"{key} 的值必须是十进制整数：收到 {raw!r}（`config` 表只存整数文本，"
                "坏值不会兜底成某个数）") from None
        if not 0 <= value <= 2 ** 63 - 1:
            raise UsageError(
                f"{key} 的值必须在 0 .. 2**63-1：收到 {raw!r}（负数会让「剩余额度」"
                "算成比额度还大，再大 SQLite 都存不下）")
        before = appdb.config_get(conn, key)
        # 顺序承重：`_audit` 不提交，`config_set` 的 `with conn:` 把两笔一起提交。
        _audit(conn, session, "mm-config --set", affected_rows=1,
               note=f"{key}：{before} → {value}")
        appdb.config_set(conn, key, value)
        if args.json:
            _json_out("mm-config", mode="set", key=key,
                      before=None if before is None else int(before), value=int(value))
            return EXIT_OK
        print(f"# 已设置 {key}：{before} → {value}"
              "（阈值每次从 config 读，不缓存——下一次命令立刻生效）")
        return EXIT_OK
    finally:
        conn.close()


# ---- 参数解析 ----

def _mm_history_kind_help() -> str:
    """`mm-history <kind>` 的合法取值：**取决于库的 schema**，不是一张写死的表。

    默认 schema 只有 5 类（`DEFAULT_SCHEMA` 里**没有** `comment`）⇒ 把 `comment` 写进
    help 就是在默认库上广告一条必然 `ValueError` 的 kind。名字与个数从
    `multimodel.DEFAULT_SCHEMA` **算出来**：默认集变了，这句说明跟着变，不会留下
    一句过期广告。自定义 schema 可以声明别的 kind——那由库自己决定，help 不替它承诺。
    """
    names = " / ".join(multimodel.DEFAULT_SCHEMA)
    return (f"实体类型（**取决于库的 schema**；默认 {len(multimodel.DEFAULT_SCHEMA)} 类："
            f"{names}；自定义 schema 里声明的其他 kind 也可以）")


def _subcommand_names(parser: argparse.ArgumentParser) -> list[str]:
    """解析器里注册的全部子命令名（`--help` 与实际分派用的是同一份）。"""
    for action in parser._actions:
        if hasattr(action, "_name_parser_map"):
            return list(action._name_parser_map)
    return []


#: 顶层 `--help` 的四层（T-14）：**读面 / 制品 / 运维 / 治理**。
#:
#: 为什么分层：44 条平铺时，"哪条是读、哪条会改盘"只能靠读每行说明。四层让读者先按
#: **权限与后果**定位，再找命令——而 T-23 的权限表正是"命令 × 角色"这个二维形状，
#: 分层就是在命令那一维上把同类收在一起。
#:
#: ⚠️ 名单**必须覆盖全部子命令**（`tests/test_m7_help.py` 按注册表核对）。新增一条命令
#: 忘了归类，会落在"其他（未归类）"那一节里露出来——**不许**静默消失。
TOP_HELP_LAYERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("读面（查询 / 检索 / 看数据）",
     ("mm-query", "mm-relational", "mm-hybrid",
      "mm-vector", "mm-events", "mm-timeline", "mm-graph", "mm-explain", "mm-info",
      "mm-stats", "mm-profile", "mm-status", "mm-history", "mm-version", "mm-audit",
      "mm-quota", "mm-agg", "mm-graph-stats", "mm-event", "mm-event-list",
      "mm-batch", "mm-ui")),
    ("制品（导入 / 导出 / 快照 / 复现）",
     ("mm-import", "mm-export", "mm-snapshot", "mm-restore", "mm-repro")),
    ("运维（体检 / 重建 / 回收 / 迁移）",
     ("mm-rebuild", "mm-compact",
      "mm-verify", "mm-rekey", "mm-crawl")),
    ("治理（账号 / 工作区 / 申请 / 配额 / 语料）",
     ("mm-account", "mm-login", "mm-logout", "mm-workspace", "mm-ws-add", "mm-ws-remove",
      "mm-request", "mm-config", "mm-corpus-add", "mm-corpus-update", "mm-corpus-delete",
      "mm-event-sign")),
)

#: 未归类的子命令挂在这一节（**必须为空**；不空就是"新增命令忘了分层"）。
TOP_HELP_LEFTOVER = "其他（未归类）"


def _regroup_subcommand_help(text: str, names: set[str]) -> str:
    """把顶层 `--help` 里那张子命令表按四层重排。**只动这一张表**。

    ## 为什么是"事后重排"而不是 argparse 的分组

    `add_subparsers()` 生成的是一个**位置参数动作**，argparse 没有"给子命令分组"的机制：
    `add_argument_group()` 分的是**选项**（实测：子命令仍然整块出现在 `positional
    arguments:` 下）。可选的两条路是"自定义 Formatter"（要接管 `_format_action`，把
    argparse 的私有排版规则重写一遍）或"重排它已经排好的文本"。

    这里选后者：**每一条的正文原样搬运**，只在层与层之间插入标题行。代价是 20 行字符串
    处理，收益是不碰 argparse 的排版规则——`--help` 的换行/缩进仍然由 argparse 决定。

    **每条子命令自己的 `--help` 不受影响**：那个由它自己的 `ArgumentParser` 渲染，
    与本函数（只作用于顶层）无关。
    """
    lines = text.split("\n")
    try:
        start = next(index for index, line in enumerate(lines)
                     if line.strip() == "positional arguments:")
    except StopIteration:
        return text
    # 这一节在哪结束：第一条"顶格且非空"的行（顶层解析器的下一节标题或 epilog）
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line and not line.startswith(" "):
            end = index
            break
    if start + 1 >= len(lines):
        return text

    # 切成"每条一块"：块首是 `    <已知命令名>`，缩进更深的行算它的续行。
    entries: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines[start + 2:end]:
        stripped = line.strip()
        head = stripped.split()[0] if stripped else ""
        if line.startswith("    ") and head in names:
            current = head
            entries[current] = [line]
        elif current is not None and line.startswith("      "):
            entries[current].append(line)
        elif current is not None and not stripped:
            entries[current].append(line)
    grouped: list[str] = []
    placed: set[str] = set()
    for title, members in TOP_HELP_LAYERS:
        blocks = [entries[name] for name in members if name in entries]
        if not blocks:
            continue
        grouped.append(f"    ── {title} ──")
        for block in blocks:
            grouped.extend(block)
        placed.update(name for name in members if name in entries)
    leftover = [entries[name] for name in entries if name not in placed]
    if leftover:
        grouped.append(f"    ── {TOP_HELP_LEFTOVER} ──")
        for block in leftover:
            grouped.extend(block)
    return "\n".join(lines[:start + 2] + grouped + lines[end:])


class _LayeredArgumentParser(argparse.ArgumentParser):
    """顶层解析器：`--help` 的子命令表按四层重排（T-14）。

    **只覆盖顶层**：子命令各自的解析器仍是普通 `ArgumentParser`，它们的 `--help`
    与加这一层之前逐字节相同。
    """

    def format_help(self) -> str:
        return _regroup_subcommand_help(super().format_help(),
                                        set(_subcommand_names(self)))


# ── 子命令注册：按 `--help` 的四节（读面 / 制品 / 运维 / 治理）分块 ──
#
# 拆成函数**只挪位置**：help / metavar / default / required / type / choices 与注册
# 顺序都与拆之前逐条相同（判据：CLI golden 的 `--help` 全文逐字节一致）。
#
# **为什么是六个函数而不是四个**：`_regroup_subcommand_help` 只在**顶层展示**时按
# 四节重排，注册顺序仍由 argparse 的 `_name_parser_map` 决定（`invalid choice` 的
# 候选名单就按它列）。原顺序里「读面」与「治理」交替出现三次，于是每段连续区间
# 一个函数，`_build_parser` 里按原顺序调用：读面 → 治理 → 读面 → 制品 → 读面 → 治理。
#
# 本文件里没有「运维」那节的命令：`mm-verify` / `mm-rebuild` / `mm-compact` /
# `mm-rekey` / `mm-crawl` 都在 `mmcmd/` 里注册（见 `mmcmd.register_all`）。

def _register_read_query_parsers(sub: argparse._SubParsersAction) -> None:
    """读面（第 1 段）：mm-query / mm-hybrid / mm-history / mm-status /
    mm-version / mm-info。"""

    _register_mm_query_parsers(sub)
    _register_mm_status_parsers(sub)


def _register_mm_query_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-query` / `mm-hybrid` / `mm-history`（线 5 的门面 + 版本序列）。"""

    # ---- 线 5 的门面：`mm-query`（查询语言）与 `mm-hybrid`（旗标版）----
    p_mm_query = sub.add_parser(
        "mm-query", help="多模型**查询语言**：一条语句同时说图、关系、向量（线 5）",
        description=(
            "与 `mm-hybrid` 是同一套执行管道，差别是条件写成**一条语句**：\n\n"
            "  FIND answer FOLLOWING \"<url_token>\"\n"
            "       [WHERE voteup_count > <整数>]\n"
            "       SIMILAR \"<文本>\"   或 VECTOR <0.1, 0.2, …>\n"
            "       [TOP <整数>] [PLAN auto|graph_first|relational_first|vector_first]\n\n"
            "`EXPLAIN` 写在最前面就只出计划（含两条路的代价与选它的理由）。\n"
            "`WHERE` 今天**只支持** `voteup_count > <非负整数>`——因为执行器真的只下推\n"
            "这一个条件；写别的会**当场报错并说清理由**，而不是被'理解'成一个近似条件。\n"
            "`FOLLOWING` 收的是**人能读的 `url_token`**（主页地址里那一段），\n"
            "引擎要的 `user_id` 由查询语言这一层解析。"))
    p_mm_query.add_argument("--store", required=True, help="多模型库目录")
    p_mm_query.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_mm_query.add_argument("--workspace", default=None, metavar="WS_ID",
                            help=_MM_QUERY_WORKSPACE_HELP)
    p_mm_query.add_argument("--embedding", default="hash", choices=("hash", "bge"),
                            help="算查询向量用哪个模型（默认 hash；维度按库记录的那个建）")
    p_mm_query.add_argument("statement", nargs="*", metavar="语句",
                            help="查询语句（不写的话要用 --file）")
    p_mm_query.add_argument("--file", dest="statement_file", default=None,
                            help="从文件读语句（多行的写法用这个更省事）")
    p_mm_query.add_argument("--verify", action="store_true",
                            help="跑之前先整库自检（发现缺口就不跑、返回 1）")
    p_mm_query.set_defaults(handler=_cmd_mm_query)

    # ---- 线 5 的门面：`mm-hybrid`（旗标版）----
    #
    # **不复用 `p_hybrid` 的参数**（`parents=[p_hybrid]` 之类）：复用了就会继承那条
    # `--content-ids` 桥，而"这条路上没有桥"正是本方案的全部主张（spec §4.5）。
    # 参数少一半不是省事，是三个投影同属一个库、同一个提交点之后**本来就不需要的那些**。
    p_mm = sub.add_parser(
        "mm-hybrid",
        help="多模型查询（线 5）：一个库、一个提交点，没有 content-id 桥；"
             "「我关注的人写的、赞同>100 的回答里，和这句话最像的 10 条」",
        description="线 5 的 showcase，与线 4 的 `hybrid` 的差别是**库的个数**："
                    "线 4 要 `--data-dir` + `--db` 两个库加一座 `--content-ids` 桥，"
                    "这里只有 `--store` 一个多模型库（三个投影、一个提交点），"
                    "**没有桥要有人维护**。关系条件是两个值（`--follower` / "
                    "`--min-voteup`），不是 SQL 片段。\n"
                    "`--explain` 报出两种代价、候选数 m、翻转点 m* 与选路理由——"
                    "**它照样要 `--embedding`**：多模型的计划会校验一遍查询向量"
                    "（一份跑不起来的查询不该拿到一份计划），这一点与线 4 的 "
                    "`hybrid --explain` 不同。\n"
                    "`--verify` 先跑一遍 I-MODEL 校验（`store.verify()`），"
                    "报出实体级的缺口与「该验而未验」的名字。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_mm.add_argument("--store", required=True,
                      help="多模型库目录（一个库装三种投影）；没有默认值——"
                           "默认一个目录就是替用户猜「查哪个库」")
    p_mm.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_mm.add_argument("--workspace", default=None, metavar="WS_ID",
                      help=_MM_HYBRID_WORKSPACE_HELP)
    p_mm.add_argument("--follower", required=True, help="关注者 id（图那一侧的起点）")
    p_mm.add_argument("--min-voteup", type=int, default=100, help="赞同数下界（默认 100）")
    p_mm.add_argument("--query", required=True,
                      help="查询文本（**必填**：混合检索要先有一句查询词才有名次；要编码，"
                           "需要 --embedding）。空串 / 只有空白 ⇒ **退 3** 并说清"
                           "「先填查询词」——不静默返回一批没有名次的行")
    p_mm.add_argument("-k", type=int, default=10, help="返回条数（默认 10）")
    # 可选值**从定义处取**（`multimodel.HYBRID_ORDERS` 是那条规则唯一的一份权威，
    # `_check_hybrid_order` 用的就是它）。写限定名而不是 `from … import HYBRID_ORDERS`：
    # 那个名字在 cli.py 里已经被线 4 的 `db.HYBRID_ORDERS` 占着（见顶部 import 处的说明）。
    p_mm.add_argument("--order", choices=list(multimodel.HYBRID_ORDERS), default="auto",
                      help="auto 按算出来的两个代价选（默认）；也可以钉死 "
                           "graph_first / relational_first / vector_first（调试开关）")
    p_mm.add_argument("--embedding", choices=["hash", "bge"], default="hash",
                      help="查询文本的编码模型；必须与建库时的一致——不一致在**开库时**"
                           "报错，不给噪声名次（默认 hash）")
    p_mm.add_argument("--verify", action="store_true",
                      help="先跑一遍 I-MODEL 校验（store.verify()），把结论打出来；"
                           "发现缺口时退出码非 0")
    p_mm.add_argument("--explain", action="store_true",
                      help="只算计划：报出两种代价、候选数 m、翻转点 m* 与选路理由"
                           "（**照样需要 --embedding**，见说明）")
    p_mm.set_defaults(handler=_cmd_mm_hybrid)

    # ---- 线 6：`mm-history`（版本序列；只读版本账，不需要模型）----
    #
    # 挂 `--store`（要打哪个库）与 `--app-db`（session 靠它定位；spec §6.1："所有 `mm-` 命令
    # 都接受 --app-db"）。`--embedding` 不加：版本序列只读 `versions.log` /
    # `versions-by-key.tsv` / `commits.log`，一个向量都不读（D-13 的原例就是它）。
    p_history = sub.add_parser(
        "mm-history",
        help="某个实体的版本序列（seq / 内容摘要 / 墓碑状态 / 三时间轴）；只读、不需要模型",
        description="`HISTORY OF <key>`（spec-1 §6.2）：按 seq 升序列出这个实体的每一版。\n\n"
                    "每条报出：seq、内容摘要（该版 payload 的 sha256 与字节数，**不吐正文**）、"
                    "墓碑状态（被后续版本换掉的那一版给 dead_seq）、以及三时间轴"
                    "（created_at / updated_at **按 payload 原样显示**——它们是用户数据，"
                    "不按库时区改写；只有入库时间（来自 commits.log）按 "
                    "Asia/Shanghai 显示）。\n\n"
                    "`--as-of SEQ` 把版本序列裁到那一刻（缺省 = 当前 head）：还没发生的版本"
                    "不列，死在那之后的版本在那一刻仍记为活着。`--store` 必须是**已经建好**"
                    "的多模型库目录——打错的路径不会被顺手建出来。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_history.add_argument("kind", help=_mm_history_kind_help())
    p_history.add_argument("src_id", help="实体 id（与该 kind 的身份空间一致）")
    p_history.add_argument("--store", required=True,
                           help="多模型库目录（必须已经建好；没有默认值——默认一个目录 "
                                "就是替用户猜查哪个库）")
    p_history.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_history.add_argument("--as-of", dest="as_of", type=int, default=None, metavar="SEQ",
                           help="看哪一刻的版本序列（缺省 = head）")
    p_history.add_argument("--json", action="store_true",
                           help="**只**输出机器可读的 JSON（`{\"versions\":[…]}`，单行、键序定死）；"
                                "不给它就只有人读的表。两种形态的版本集合相同")
    p_history.set_defaults(handler=_cmd_mm_history)


def _register_mm_status_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-status` / `mm-version` / `mm-info`（只读预检与库信息）。"""

    # ---- 线 6：`mm-status` / `mm-version`（**只读**：预检 + 看某一版的变化）----
    #
    # 两条都挂 `--store`（必填：要开语料库读行段与版本账）与 `--app-db`（session 靠它定位；
    # spec §6.1："所有 `mm-` 命令都接受 --app-db"）。**都没有** `--embedding`（一个向量
    # 都不读）、**都没有** `--data-dir`（那是 doc 库的库域）。
    p_status = sub.add_parser(
        "mm-status",
        help="预检一批实体：在库 / 墓碑 / 在不在给定区 / 还在哪些区 / 版本数（只读）",
        description="一批实体的**状态预检**（前端按钮「点之前」就要能说出状态）。\n\n"
                    "每个 id 一行：`在库里` / `墓碑` / `在区 <--workspace>`（只在给了\n"
                    "`--workspace` 时出现）/ `版本数` / `还在这些区`（只列当前身份**能\n"
                    "枚举**的区：自己的 + 共享给自己的，与 `mm-workspace --list` 同一份）。\n\n"
                    "**「库里没有」不是错误**：这是预检，那一行写 `在库里：否`、退出码 0\n"
                    "（预检报错就等于按钮无法先说话）。`--workspace` 指别人的 private 区\n"
                    "⇒ 3（权限），不是「不在区里」。\n\n"
                    "**只读**：不写 `app.db`、不写语料库、不写审计（跑前后 head 与 audit\n"
                    "行数都不变）。`--json` 只输出 JSON，整份可 `json.loads`。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_status.add_argument("--store", required=True,
                          help="多模型库目录（必须已经建好；行段与版本账都在这里）")
    p_status.add_argument("--kind", required=False, default=None,
                          help=_mm_history_kind_help() + "（批量模式下可省，由清单决定）")
    p_status.add_argument("--ids", default=None, metavar="PATH",
                          help="**批量预检**：每行 `kind src_id`（或只写 id 并给 `--kind`）；"
                               "上限 **1000** 条；一次只能一个 kind")
    p_status.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                          help="**批量预检**：键源换成一份制品")
    p_status.add_argument("--src_id", required=False, action="append", metavar="ID",
                          help="实体 id（**可重复**给多个；输出按**给入顺序**一行一个）")
    p_status.add_argument("--workspace", default=None, metavar="WS_ID|main",
                          help="问「在不在这个区」（`main` = 主工作区 = 全库；缺省不问）")
    p_status.add_argument("--json", action="store_true",
                          help="**只**输出机器可读的 JSON（`{\"items\":[…]}`，单行、键序定死）；"
                               "不给它就只有人读的行。两种形态的条目集合相同")
    p_status.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_status.set_defaults(handler=_cmd_mm_status)

    p_version = sub.add_parser(
        "mm-version",
        help="某一刻可见的那一版的列值 + 与上一版的差异（只读；缺省 = head）",
        description="看**某一版**的列值，以及它与**上一版**的差异（只列变了的列）。\n\n"
                    "`--at SEQ` 是一个**时刻**（缺省 = head）：报那一刻**可见**的那一版\n"
                    "（与 `mm-history --as-of` 同一个口径）。`--at` 超过 head ⇒ 3；\n"
                    "实体从没入库 ⇒ 1；那一刻还没有它 / 它已被删 ⇒ 0 并说清是哪一种。\n\n"
                    "差异的旧值来自**上一版**那一行（`read_at(上一版的 seq)`），不是当前\n"
                    "head 的那一行。第一版没有「上一版」⇒ 差异段写「这是第一版」。\n\n"
                    "**只读**：不写 `app.db`、不写语料库（跑前后 head 与 audit 行数不变）。\n"
                    "`--json` 只输出 JSON（`columns` 与 `MultiModelStore.read_at(SEQ)`\n"
                    "读出来的那一份**同源**）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_version.add_argument("--store", required=True,
                           help="多模型库目录（必须已经建好；行段与版本账都在这里）")
    p_version.add_argument("--kind", required=True, help=_mm_history_kind_help())
    p_version.add_argument("--src_id", required=True,
                           help="实体 id（与该 kind 的身份空间一致）")
    p_version.add_argument("--at", type=int, default=None, metavar="SEQ",
                           help="看哪一刻可见的那一版（缺省 = head；> head ⇒ 3）")
    p_version.add_argument("--json", action="store_true",
                           help="**只**输出机器可读的 JSON（单行、键序定死）；"
                                "不给它就只有人读的表")
    p_version.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_version.set_defaults(handler=_cmd_mm_version)

    # ---- 线 6：`mm-info`（多模型**库信息**；库域 = `--store`）----
    #
    # 看的是**多模型库**这一套：`schema.json` / `commit.json` 的 head 与 next_seq /
    # 每个 kind 的活行 / 声明过的索引。
    # `--embedding` **没有**：只读提交点与行段，一个向量都不读。
    p_mm_info = sub.add_parser(
        "mm-info",
        help="多模型库信息：库路径 / store_id / head / next_seq / 各 kind 活行数 / 索引数（只读）",
        description="**多模型库**的库信息（库域 = `--store`）。\n\n"
                    "输出字段：`库路径` / `store_id`（sha256(绝对路径)[:12]）/ `head`"
                    "（已提交的最大 seq）/ `next_seq`（下一个要发的\n"
                    "号）/ `活行 <kind>`（每个 kind 一行：已提交且未被墓碑遮住的行）/\n"
                    "`索引数`（声明过的二级索引总数；主键索引无条件维护，不在读数里）。\n"
                    "`head` 与 `next_seq` 都**只从提交点读**（允许空洞，不用 `next_seq-1` 反推）。\n\n"
                    "**只读**：一个字节都不写（也不懒建空段文件）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_mm_info.add_argument("--store", required=True,
                           help="多模型库目录（必须已经建好；没有默认值——默认一个目录就是"
                                "替用户猜看哪个库）")
    p_mm_info.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_mm_info.add_argument("--json", action="store_true",
                              help="整份输出成一个 JSON（command + 这个命令的读数；与人类表格同一份，不套二层信封）")
    p_mm_info.set_defaults(handler=_cmd_mm_info)


def _register_governance_parsers(sub: argparse._SubParsersAction) -> None:
    """治理（第 1 段）：账号（mm-account / mm-login / mm-logout）、工作区
    （mm-workspace / mm-ws-add / mm-ws-remove）、申请（mm-request）、语料
    （mm-corpus-add / mm-corpus-update / mm-corpus-delete）。"""

    _register_account_parsers(sub)
    _register_workspace_parsers(sub)
    _register_ws_member_parsers(sub)
    _register_request_parsers(sub)
    _register_corpus_parsers(sub)


def _register_account_parsers(sub: argparse._SubParsersAction) -> None:
    """账号与登录：`mm-account` / `mm-login` / `mm-logout`（只看 app.db）。"""

    # ---- 线 6：`mm-account`（**只看 app.db**：账号与口令，不碰语料库）----
    #
    # 四个模式：`--init` 是"未登录不许跑 `mm-*`"的**唯一豁免**（仅空表），`--add` /
    # `--list` / `--remove` **仅 admin**（身份由 `_open_app_db` + `_require_identity`
    # 解析，角色由 `_require_admin` 现查）。`--app-db` 必须有（session 与账号都靠它定位）；
    # `--store` / `--data-dir` **刻意没有**：这条命令不打开语料库，挂一个没人读的参数
    # 就是"库域"这句话的洞本身。
    p_account = sub.add_parser(
        "mm-account",
        help="账号管理：--init 引导第一个 admin（免登录）；--add / --list / --remove 仅 admin",
        description="账号与口令存放在**旁路库** `app.db`（不是语料库）：缺省 "
                    "`<仓库根>/data/app.db`，用 `--app-db` 覆盖。\n\n"
                    "`--init <name>` 是**引导**：仅当 `principal` 表为空时可用，且**不要求"
                    "登录**（\"未登录不许跑 mm-*\"的唯一豁免）。口令由 `--password` 或"
                    "环境变量 `SENTIDB_PASSWORD` 给，**没有默认口令**；没给口令时"
                    "连库文件都不会建。\n\n"
                    "`--add <name> [--role admin]` 建账号（role 缺省 **user**——要 admin "
                    "必须显式给），`--list` 列账号，`--remove <name|id>` 删账号（调 "
                    "`_purge_principal`：工作区与成员行一并删、`audit` 与 `quota` 历史保留）。"
                    "`--list --status` 在四列后**追加**五列（工作区数 / 今日次 / 本月次 / "
                    "今日字节 / 凭据）；`--status` 是 `--list` 的附加开关，单独给 ⇒ 3。"
                    "`凭据` 说的是 session 文件**存在且未过期**（**不是「在线」**）。"
                    "这四个模式**仅 admin**：未登录 ⇒ 3，user ⇒ 3。**删最后一个 admin ⇒ 3**"
                    "（否则表非空 ⇒ `--init` 永久失效，库只能读）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_account.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_account.add_argument("--json", action="store_true",
                          help="整份输出成一个 JSON（列表用 items；写动作给回执 command/mode/outcome/标识）")
    p_account.add_argument("--disable", default=None, metavar="NAME",
                           help="停用账号（**仅 admin**）：status → disabled，登录与所有命令都拒")
    p_account.add_argument("--enable", default=None, metavar="NAME",
                           help="恢复账号（仅 admin）：status → active（从 disabled / readonly 都行）")
    p_account.add_argument("--passwd", default=None, metavar="NAME",
                           help="改口令（仅 admin）：**换新盐**重算散列，并让该账号的凭据立即失效")
    p_account.add_argument("--init", metavar="NAME", default=None,
                           help="空表时引导第一个管理员（名字）；表里已有账号则拒绝")
    p_account.add_argument("--add", metavar="NAME", default=None,
                           help="建一个账号（仅 admin；role 缺省 user）")
    p_account.add_argument("--list", action="store_true",
                           help="列出账号 id / name / role / created_at（仅 admin）")
    p_account.add_argument("--status", action="store_true",
                           help="给 `--list` **追加**状态列（工作区数 / 今日次 / 本月次 / "
                                "今日字节 / 凭据）；**仅 admin**，必须与 --list 一起用")
    p_account.add_argument("--remove", metavar="NAME|ID", default=None,
                           help="删一个账号（仅 admin；不许删最后一个 admin）")
    p_account.add_argument("--role", choices=("admin", "user"), default=None,
                           help="--add 建出来的角色（缺省 user；admin 必须显式给）。"
                                "--init 不接受它：引导出来的永远是 admin")
    p_account.add_argument("--password", default=None, metavar="PWD",
                           help="口令（也可以给环境变量 SENTIDB_PASSWORD；两者都没有就"
                                "按用法错误拒绝）")
    p_account.set_defaults(handler=_cmd_mm_account)

    # ── 已引导好之后：`mm-login` / `mm-logout`（凭据文件在 `<app-db 目录>/.sentidb/`）──
    #
    # `mm-login` 要 `--store`（要算 `store_id` 并把它写进 session：`at_seq` / `request.seq`
    # 都是"某个库的 head"，一个 app.db 只服务一个 store）；`mm-logout` **不要** `--store`
    # （它只删凭据文件，与哪个库无关）。两条都**只接受 `--app-db`**：`--data-dir` 属于
    # doc 库那条路，挂在这里就是"库域"这句话的洞。
    p_login = sub.add_parser(
        "mm-login",
        help="登录：把身份写进 <app-db 目录>/.sentidb/<principal_id>.session（每 principal 一个文件）",
        description="按账号名 + 口令登录，把身份写进 `<app-db 的目录>/.sentidb/"
                    "<principal_id>.session`。\n\n"
                    "**每个 principal 一个文件**（不是一份共享的 session）：单文件会让后登录者"
                    "静默顶替前一个人，那不是\"没做并发\"，那是**越权**。文件里只有 "
                    "`principal_id` / `store_id` / `expires_at` 三个键，**不放口令**。\n\n"
                    "`--store` 是必需的：`store_id = sha256(store 绝对路径)[:12]` 要写进 session，"
                    "而这个 app.db **只服务一个 store**——已有 session 绑的是别的 store 时登录"
                    "会被拒（3），且一个字节都不写。换库请先 `mm-logout --principal <name>`。\n\n"
                    "TTL 缺省 32 天，可用环境变量 `SENTIDB_SESSION_TTL`（秒）注入。"
                    "过期判定是 `expires_at <= now`。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_login.add_argument("name", help="账号名（`mm-account --init` 引导的那个）")
    p_login.add_argument("--store", required=True,
                         help="多模型库目录（登录要算它的 store_id；没有默认值——默认一个目录 "
                              "就是替用户猜绑哪个库）")
    p_login.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_login.add_argument("--password", default=None, metavar="PWD",
                         help="口令（也可以给环境变量 SENTIDB_PASSWORD；都没有就按用法错误拒绝）")
    p_login.set_defaults(handler=_cmd_mm_login)

    p_logout = sub.add_parser(
        "mm-logout",
        help="登出：删本 principal 的 session 文件（别的 principal 不受影响）",
        description="删掉**本 principal 自己的** session 文件："
                    "`<app-db 的目录>/.sentidb/<principal_id>.session`。\n\n"
                    "不给 `--principal` 时按**恰好一个有效 session** 解析身份（D-49）："
                    "一个有效 session 都没有 ⇒ 3（未登录）；都在有效期外 ⇒ 3 且文案含 "
                    "`session expired`（与\"未登录\"同码**不同文案**）；有两个及以上 ⇒ 3 并"
                    "**列出这些人的名字**，要你用 `--principal <name>` 指定——**绝不猜"
                    "最近登录的那个**（猜 = alice 的命令按 bob 的身份执行）。\n\n"
                    "`--principal <name|id>` 只删那一个人的文件；它不存在 ⇒ 3。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_logout.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_logout.add_argument("--principal", default=None, metavar="NAME|ID",
                          help="显式指定登出哪个 principal（名字或 id）；不给就只能按“恰好"
                               "一个有效 session”确定身份")
    p_logout.set_defaults(handler=_cmd_mm_logout)


def _register_workspace_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-workspace`（工作区本身；成员是下面的 `mm-ws-add` / `mm-ws-remove`）。"""

    # ── 线 6：`mm-workspace`（7 个模式；工作区本身，成员是下面的 `mm-ws-add` / `mm-ws-remove`）──
    #
    # 挂 `--store`（`workspace.store_id` 要落盘、session 绑定也要校验）与 `--app-db`
    # （区与当前区都在旁路库）。`--embedding` **没有**：它一个向量都不读。
    # 模式**不用 argparse 的互斥组**：英文的 "one of … is required" 说不清 7 个模式各做什么，
    # 也压不住"给两个模式"的那种错（见 `_cmd_mm_workspace` 开头那两句中文）。
    p_workspace = sub.add_parser(
        "mm-workspace",
        help="工作区：--list / --all / --members / --create / --select / --update / --rename / "
             "--delete / --share / --unshare",
        description="个人工作区（主库的静态 key 子集）的管理。**主工作区不入表**："
                    "`--list` 给它合成一行（ws_id 显示成 `main`，规模不按成员算——它就是全库），"
                    "`--select main` 切回去（写 `ws_id = NULL`）。\n\n"
                    "**寻址只认 `ws_id`**：名字允许跨 owner 重名、只用于显示，所以 "
                    "`--select` / `--rename` / `--delete` / `--share` / `--unshare` 的目标"
                    "一律是 ws_id。\n\n"
                    "`--list` 列出**自己的区 + shared 给自己的区**，标当前区与规模；别人的 "
                    "`private` 区不出现（P11a）。`--all` 是**另一个模式、仅 admin**：列出"
                    "当前库**全部**工作区（所有 owner、所有可见性，带 owner 名字），"
                    "`--list` 的可见性一个字都不改——两条命令的差别是**契约**，不是实现细节。"
                    "`--create` **不自动切过去**。"
                    "`--members <ws_id>` 列出该区的**成员实体**（kind / src_id / 加入于 at_seq / "
                    "在库里的状态）——「已删/墓碑」= 主库没有它的活行（成员行会保留、查询看不见），"
                    "所以要开语料库；能看该区的人（owner / 收到 shared / admin）才能用，"
                    "其余 ⇒ 3（拒绝与空区**分得开**：空区退 0 + 一行说明）。"
                    "`--rename` / `--share` / `--unshare` 仅 owner；`--delete` 是 owner 或 "
                    "admin（admin 不能替别人改内容）。删区只删 member / workspace / 相关 "
                    "current_workspace 行，并把指向它的未决申请置 rejected（语料零字节变动）。\n\n"
                    "规模上限从 `config` 读：每人最多 20 个区（每区 1,000 key 那条依赖成员"
                    "语义，归 T-f）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_workspace.add_argument("--store", required=True,
                             help="多模型库目录（工作区的 store_id 按它的绝对路径算；"
                                  "没有默认值——默认一个目录就是替用户猜绑哪个库）")
    p_workspace.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_workspace.add_argument("--json", action="store_true",
                             help="整份输出成一个 JSON（列表用 items；写动作给回执 command/mode/outcome/标识；--update 的时间是**观测时间**）")
    p_workspace.add_argument("--list", action="store_true",
                             help="列出主工作区（合成一行）+ 自己的区 + 共享给自己的区"
                                  "（标当前区与规模）")
    p_workspace.add_argument("--all", action="store_true",
                             help="列出**当前库的全部**工作区（所有 owner、所有可见性，"
                                  "带 owner 名字；**仅 admin**）。与 --list 语义不同："
                                  "--list 仍然看不到别人的 private 区")
    p_workspace.add_argument("--members", metavar="WS_ID", default=None,
                             help="列出该区的**成员实体**（kind / src_id / 加入于 at_seq / "
                                  "在库里的状态）。「已删/墓碑」= 主库没有它的活行；"
                                  "能看该区的人（owner / 收到 shared / admin）才能用")
    p_workspace.add_argument("--create", metavar="NAME", default=None,
                             help="建一个个人工作区（每人上限从 config 读；**不自动切过去**）")
    p_workspace.add_argument("--select", metavar="WS_ID|main", default=None,
                             help="切换当前工作区（`main` = 主工作区，写 ws_id = NULL）；"
                                  "只认 ws_id；切过去会记下「上次进入」")
    p_workspace.add_argument("--update", metavar="WS_ID", default=None,
                             help="把这个区钉到**当前 head**（D-02 的「更新」：全区一起走，"
                                  "不逐条刷；再加成员会把它抬到能看见新成员的位置）。"
                                  "已经是 head ⇒ 退 0 + 「已经是最新」；读数用观测时间，"
                                  "不显示版本号。仅 owner")
    p_workspace.add_argument("--dry-run", action="store_true",
                             help="配 `--update`：只报「观测于 … · N 条可更新 → 更新到 …」"
                                  "（N-03），库**一个字节都不写**。N 是「区内有多少条成员"
                                  "在 corpus_seq 之后又被观测过」，按版本账逐键算")
    p_workspace.add_argument("--rename", nargs=2, metavar=("WS_ID", "NEW_NAME"), default=None,
                             help="改名（仅 owner）")
    p_workspace.add_argument("--delete", metavar="WS_ID", default=None,
                             help="删区（owner 或 admin）：只删 member / workspace / 相关 "
                                  "current_workspace 行，指向它的未决申请置 rejected")
    p_workspace.add_argument("--share", metavar="WS_ID", default=None,
                             help="把可见性改成 shared（仅 owner；别人只能读 shared 的区）")
    p_workspace.add_argument("--unshare", metavar="WS_ID", default=None,
                             help="把可见性改回 private（仅 owner）")
    p_workspace.set_defaults(handler=_cmd_mm_workspace)


def _register_ws_member_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-ws-add` / `mm-ws-remove`（工作区的**成员集**：取景，不是语料）。"""

    # ── 线 6：`mm-ws-add` / `mm-ws-remove`（工作区的**成员集**：取景，不是语料）──
    #
    # 两条都挂 `--store`（要读 head；`mm-ws-add` 还要判"主库有活行"）与 `--app-db`
    # （成员行与区都在旁路库）。`--embedding` **没有**：一个向量都不读。
    # `--workspace` 与 `mm-query` / `mm-hybrid` 是**同一份说明**（覆盖、不改表）；不给就
    # 落在 `--select` 存下的当前区。主工作区没有成员集 ⇒ 3。
    p_ws_add = sub.add_parser(
        "mm-ws-add",
        help="把一个实体加进工作区的成员集（仅 owner；主库无 ⇒ 转申请并扣一次配额；"
             "follow / 额度耗尽 ⇒ 3）",
        description="把一个实体加进工作区的成员集，按「主库有没有活行」分两条路（spec §6.2）：\n"
                    "主库**有** ⇒ 只写 `app.db` 的 `member` 一行（`op='add'`，`at_seq` =\n"
                    "写入时读到的 head），**语料零字节变动**；主库**没有** ⇒ **转申请**：\n"
                    "扣一次命令配额 + 写 `request(pending)`，**不写成员行**、`head` 不变，\n"
                    "等 admin 用 `mm-request --approve` 审批（D-46 的拆分）。`follow` 是边，\n"
                    "不进工作区 ⇒ 3。\n"
                    "命令次数额度耗尽（日 / 月，阈值从 `config` 读）⇒ 3，消息\n"
                    "`配额不足：剩余 0 次`；同一 key 已有未结申请时走幂等分支，**不扣也不拒**。\n\n"
                    "目标区：`--workspace <ws_id>`（覆盖）→ `--select` 存下的当前区；主工作区\n"
                    "没有成员集 ⇒ 3。**仅 owner**：admin 也不能替别人加成员。\n"
                    "每区 key 数上限从 `config` 的 `workspace.max_keys` 读（缺省 1000）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_ws_add.add_argument("kind", nargs="?",
                          help="实体类型（user / question / answer / article / pin / comment；"
                               "follow 是边，不收）")
    p_ws_add.add_argument("src_id", nargs="?",
                          help="实体的 id（按 kind 归一：数字型只收十进制数字串，user 是 32 位 hex）")
    p_ws_add.add_argument("--store", required=True,
                          help="多模型库目录（要读 head；『主库有没有这个实体』也在这里判）")
    p_ws_add.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_ws_add.add_argument("--json", action="store_true",
                          help="整份输出成一个 JSON 回执（command / mode / outcome / 结果标识；不套二层信封）")
    p_ws_add.add_argument("--title", default=None, metavar="标题",
                          help="流程 B（主库没有这条 ⇒ 转申请）时写给审批人看的标题；"
                               "**这是申请人的说法、不是权威标题**（入库后以库里的为准）")
    p_ws_add.add_argument("--ids", default=None, metavar="PATH",
                          help="**批量入区**：每行 `kind src_id`（或只写 id 并给 `--kind`）；"
                               "与 `--from` 恰好一个；上限 **1000** 条；逐条报结果")
    p_ws_add.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                          help="**批量入区**：候选池换成一份制品（每行天然是 (kind, src_id)）")
    p_ws_add.add_argument("--dry-run", action="store_true",
                          help="批量模式下只看「会加多少条、要扣几次配额」，不写盘")
    p_ws_add.add_argument("--workspace", default=None, metavar="WS_ID",
                          help=_WORKSPACE_HELP_COMMON)
    p_ws_add.set_defaults(handler=_cmd_mm_ws_add)

    p_ws_remove = sub.add_parser(
        "mm-ws-remove",
        help="把一个实体从工作区的成员集移出（仅 owner；只改取景，主库实体还在）",
        description="把一个 key 从工作区的成员集移出：只写 `app.db` 的 `member` 一行\n"
                    "（`op='remove'`，`at_seq` = 写入时读到的 head），**主库实体还在**、\n"
                    "语料零字节变动。实体已经被 admin 删掉也能移出（写入守卫只管 `add`）。\n\n"
                    "目标区与权限规则与 `mm-ws-add` 完全一致（`--workspace` 覆盖 → 当前区；\n"
                    "主工作区 ⇒ 3；**仅 owner**）。重复移出不写（幂等）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_ws_remove.add_argument("kind", nargs="?",
                             help="实体类型（user / question / answer / article / pin / comment；"
                                  "follow 是边，不在工作区里）")
    p_ws_remove.add_argument("src_id", nargs="?", help="实体的 id（按 kind 归一，与 `mm-ws-add` 同一套规则）")
    p_ws_remove.add_argument("--store", required=True,
                             help="多模型库目录（要读 head；区也按它的 store_id 过滤）")
    p_ws_remove.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_ws_remove.add_argument("--json", action="store_true",
                              help="整份输出成一个 JSON 回执（command / mode / outcome / 结果标识；不套二层信封）")
    p_ws_remove.add_argument("--workspace", default=None, metavar="WS_ID",
                             help=_WORKSPACE_HELP_COMMON)
    p_ws_remove.add_argument("--ids", default=None, metavar="PATH",
                             help="**批量移出**：每行 `kind src_id`；上限 **1000** 条")
    p_ws_remove.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                             help="**批量移出**：键源换成一份制品")
    p_ws_remove.add_argument("--dry-run", action="store_true",
                             help="批量模式下只看会移出多少条，不写盘")
    p_ws_remove.set_defaults(handler=_cmd_mm_ws_remove)


def _register_request_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-request`（申请：查 / 撤回 / 审批）。"""

    # ── 线 6：`mm-request`（申请：查 / 撤回 / 审批）──
    #
    # 五个模式与 spec §6.2 一一对应，**没有 `--add`**：流程 A/B 的分派是 `mm-ws-add` 的职责
    # （同一契约不设第二个入口）。`--store` 必填（申请按 store_id 过滤、登录绑定也要它）；
    # `--app-db` 定位旁路库。`--embedding` 没有：审批的入库把**行与向量写在同一个提交点**
    # （`corpus.ingest_raw` → `store.put`），模型按库记录的那个现建（`_mm_corpus_embedding`）；
    # 抓取只在 `corpus._fetch_raw` 一处（真实网络在 `corpus._http_get`，用例注入传输层）。
    p_request = sub.add_parser(
        "mm-request",
        help="申请：--mine / --cancel 给申请人；--list / --approve / --reject 仅 admin",
        description="个人工作区的**申请**队列（spec §6.2）。\n\n"
                    "申请人：`--mine` 列自己的申请；`--cancel <id>` 撤回自己的 `pending`"
                    "（同一 key 可以重新申请；`used_cmds` 不退）。\n"
                    "admin：`--list` 列当前 store 的申请；`--approve <id>` 走流程 C——"
                    "主库已有该实体 ⇒ 直接加入（不抓取，`request.seq` 保持 NULL）；否则"
                    "按 `request.task_key` 抓取入库，**提交之后**再读 head 并写成员行；"
                    "`--reject <id> [--note]` 置 `rejected`。\n\n"
                    "配额只在转申请（`mm-ws-add` 的主库无分支）扣一次；审批通过不重复扣；"
                    "`--reject` / `--cancel` 都不退（配额记的是命令消耗）。\n"
                    "申请路径幂等：同一 key 已有 `pending` / `approved` ⇒ 返回同一 id 并"
                    "打印它的 `state`。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_request.add_argument("--store", required=True,
                           help="多模型库目录（申请按 store_id 过滤；审批要读 head 与实体）")
    p_request.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_request.add_argument("--json", action="store_true",
                           help="整份输出成一个 JSON（列表用 `items`；审批给回执 `command`/`mode`/`outcome`/`state`，与申请行最终状态一一对应）")
    p_request.add_argument("--mine", action="store_true",
                           help="列出**自己**的申请（任何登录者）")
    p_request.add_argument("--cancel", type=int, metavar="REQ_ID", default=None,
                           help="撤回自己的 pending 申请（同一 key 可重新申请；配额不退）")
    p_request.add_argument("--list", action="store_true",
                           help="列出当前 store 的申请（**仅 admin**）")
    p_request.add_argument("--ids", default=None, metavar="PATH",
                           help="**批量审批**：每行一个 request id（`--approve --ids 文件`）；"
                                "上限 **1000** 条")
    p_request.add_argument("--dry-run", action="store_true",
                           help="批量审批只看会批多少条：不抓取、不写盘、不写审计")
    p_request.add_argument("--all-pending", dest="all_pending", action="store_true",
                           help="**批量审批**：当前库所有 pending/approved 的申请")
    p_request.add_argument("--approve", type=int, metavar="REQ_ID", default=None,
                           nargs="?", const=0,
                           help="审批通过：主库已有 ⇒ 直接加入；否则抓取入库后加入（**仅 admin**）")
    p_request.add_argument("--reject", type=int, metavar="REQ_ID", default=None,
                           help="拒绝申请（**仅 admin**；配额不退）")
    p_request.add_argument("--note", default=None, metavar="TEXT",
                           help="拒绝的说明（只用于 --reject）")
    p_request.set_defaults(handler=_cmd_mm_request)


def _register_corpus_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`（语料，仅 admin）。"""

    # ── 线 6：`mm-corpus-add` / `mm-corpus-update` / `mm-corpus-delete`（**语料**，仅 admin）──
    #
    # 三条都挂 `--store`（要开语料库、要读 head）与 `--app-db`（session 与配额都在旁路库）；
    # **没有 `--embedding`**：抓取入库时模型按 `schema.json` 记的那个建
    # （`_mm_corpus_embedding`），不由用户挑——换一个模型就换一个向量空间，写进去的向量
    # 在那之后算出来的分是错的而不报错。三条里只有 delete 是"删"，所以只有它要 `--yes`。
    p_corpus_add = sub.add_parser(
        "mm-corpus-add",
        help="从平台抓取一条实体并入库（**仅 admin**；行与向量同一个提交点）",
        description="从平台抓取一条实体并入库（spec-4 §1 的 `mm-corpus-add`，**仅 admin**）。\n\n"
                    "抓取走 `corpus._fetch_raw`（`task_key` 由 `corpus.make_task_key` 唯一\n"
                    "构造），入库走 `corpus.ingest_raw`：行投影与向量投影**同一个提交点**。\n"
                    "抓到之后 raw 字节记进 `quota` 的 bytes 账（`subject = 执行者`，只入账、\n"
                    "不拒绝）。**不扣命令次数**（那本账的 +1 在「转申请那一刻」）。\n\n"
                    "抓回来的响应必须是「一条实体的行投影」（`parse_raw` 的契约）：解析在写\n"
                    "之前跑完，所以失败时语料零字节变动。\n\n"
                    "模型按库记录的 `embedding.name` 建（`HashingEmbedding` / `BgeEmbedding`），\n"
                    "认不出来的库当场拒绝——本命令没有 `--embedding` 可以覆盖它。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_corpus_add.add_argument("kind",
                              help="实体类型（user / question / answer / article / pin / "
                                   "comment；follow 是边，不收）")
    p_corpus_add.add_argument("src_id",
                              help="实体的 id（按 kind 归一：数字型只收十进制数字串，"
                                   "user 是 32 位 hex）")
    p_corpus_add.add_argument("--store", required=True,
                              help="多模型库目录（要开语料库：head、行/向量都写在这里）")
    p_corpus_add.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_corpus_add.add_argument("--strict-fields", action="store_true",
                              help="响应里有**没登记**的平台字段时拒绝（默认档是**忽略但"
                                   "点名**：那句「忽略了这些没登记的平台字段」会打在输出里）")
    p_corpus_add.set_defaults(handler=_cmd_mm_corpus_add)

    p_corpus_update = sub.add_parser(
        "mm-corpus-update",
        help="再观测一条实体：追加新版本、seq 前进（**仅 admin**；member 一行不动）",
        description="**再观测**一条已入库的实体（spec-4 §1 的 `mm-corpus-update`，"
                    "**仅 admin**）。\n\n"
                    "「改」没有流程（spec §7 末句）：本命令只追加一个**新版本**（`seq` 前进），\n"
                    "`member` 一行不动，查询自动取新版。主库里本来没有它时照常入库，并把\n"
                    "「这次是首次入库、不是新版本」在输出里说出来。\n\n"
                    "抓取/入库/配额口径与 `mm-corpus-add` **同一份实现**（`_corpus_write`）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_corpus_update.add_argument("kind",
                                 help="实体类型（user / question / answer / article / pin / "
                                      "comment；follow 是边，不收）")
    p_corpus_update.add_argument("src_id",
                                 help="实体的 id（按 kind 归一，与 `mm-corpus-add` 同一套规则）")
    p_corpus_update.add_argument("--store", required=True,
                                 help="多模型库目录（新版本写在 head 之后：seq 前进 1）")
    p_corpus_update.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_corpus_update.add_argument("--strict-fields", action="store_true",
                                 help="响应里有**没登记**的平台字段时拒绝（默认档是**忽略但"
                                      "点名**；与 `mm-corpus-add` 同一套策略）")
    p_corpus_update.set_defaults(handler=_cmd_mm_corpus_update)

    p_corpus_delete = sub.add_parser(
        "mm-corpus-delete",
        help="删一条语料实体（**仅 admin** + `--yes`；user 走 K1–K6 级联，其余只删实体）",
        description="删一条语料实体（spec-4 §1.2 的 `mm-corpus-delete`，**仅 admin**）。\n\n"
                    "`user` ⇒ 走**既有级联** K1–K6（`cascade.delete_user`）：他自己的回答 /\n"
                    "文章 / 想法 / 评论、挂在他回答下的别人的评论、follow 出边与入边，\n"
                    "**一个提交点**，删完自检。其余 kind ⇒ 引擎的 `delete_many`（实体 +\n"
                    "向量 + 关联边，一个提交点，幂等）——spec-2 §4.2 明写**不许**给非 user\n"
                    "的 kind 发明级联；`answer` 不带走评论，但会把「留下了几条评论」说出来。\n\n"
                    "**`member` 一行都不动**：指向它的成员行保留（spec §3.3）；`app.db` 上\n"
                    "唯一的写入是这一条**审计行**（`audit`：`who` 从 session 取）。\n"
                    "不可逆 ⇒ 非交互形态必须给 `--yes`（缺它且 stdin 不是终端 ⇒ 3，不会挂住\n"
                    "等输入）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_corpus_delete.add_argument("kind",
                                 help="实体类型（user / question / answer / article / pin / "
                                      "comment；follow 是边，不在语料里）")
    p_corpus_delete.add_argument("src_id",
                                 help="实体的 id（按 kind 归一，与 `mm-corpus-add` 同一套规则）")
    p_corpus_delete.add_argument("--store", required=True,
                                 help="多模型库目录（墓碑与级联写在这里；`app.db` 只多一条审计行）")
    p_corpus_delete.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_corpus_delete.add_argument("--yes", action="store_true",
                                 help="确认这次不可逆的删除（非交互环境**必须**给；"
                                      "缺它且 stdin 不是终端 ⇒ 3）")
    p_corpus_delete.set_defaults(handler=_cmd_mm_corpus_delete)


def _register_read_report_parsers(sub: argparse._SubParsersAction) -> None:
    """读面（第 2 段）：mm-audit / mm-quota / mm-relational / mm-vector /
    mm-graph。"""

    _register_audit_quota_parsers(sub)
    _register_relational_parsers(sub)
    _register_vector_parser(sub)
    _register_graph_parser(sub)


def _register_audit_quota_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-audit` / `mm-quota`（只看 app.db 的两张读表）。"""

    # ── 线 6：`mm-audit`（**读**审计表：只看 `app.db`，一个向量都不读）──
    #
    # 挂 `--app-db`（session 与审计行都在旁路库），**没有** `--store`（审计行不按库分，
    # 它是"谁在什么时候做了什么"）、**没有** `--data-dir`、**没有** `--embedding`。
    # `audit` 除主键外没有索引 ⇒ 三个过滤是全表扫（spec §6 已登记）。
    p_audit = sub.add_parser(
        "mm-audit",
        help="读审计（**仅 admin**）：最新在前，默认 --limit 50；**本命令不写审计**",
        description="读 `audit` 表：谁在什么时候、对哪个实体、做了什么（**仅 admin**）。\n\n"
                    "排序是 `id DESC`（**最新在前**）；默认 `--limit 50`：\n"
                    "`0` ⇒ **只数不列**（汇总行照出）；大于总行数 ⇒ 全部；负数 ⇒ 3。\n\n"
                    "过滤：`--who NAME`（**快照名**的等值匹配——账号被删之后它的历史行\n"
                    "仍然在、名字后缀「（已删）」）、`--cmd PREFIX`（命令名**前缀**）、\n"
                    "`--kind KIND`（`audit.target_kind`）。\n\n"
                    "**只读**：本命令不写审计（`D-59 ⑧`：读命令不写审计），也不 commit。\n"
                    "`audit` 除主键 `id` 外没有索引（spec §6）⇒ 三个过滤是全表扫。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_audit.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_audit.add_argument("--json", action="store_true",
                              help="整份输出成一个 JSON（command + 这个命令的读数；与人类表格同一份，不套二层信封）")
    p_audit.add_argument("--limit", type=int, default=50, metavar="N",
                         help="最多列几行（缺省 50；`0` = 只数不列；大于总行数 = 全部）")
    p_audit.add_argument("--who", default=None, metavar="NAME",
                         help="只看这个人的审计行（**快照名**；删号之后仍可按名字查到）")
    p_audit.add_argument("--cmd", default=None, metavar="PREFIX",
                         help="只看命令名以这个前缀开头的行（前缀就是前缀，%% 不当通配符）")
    p_audit.add_argument("--kind", default=None, metavar="KIND",
                         help="只看 target_kind 等于它的行（answer / user / question / …）")
    p_audit.set_defaults(handler=_cmd_mm_audit)

    # ── 线 6：`mm-quota`（读**两本账**：命令次数会拒绝、raw 字节只记不拒）──
    #
    # 只挂 `--app-db`：`quota` 表没有 `store_id` 列（它记的是"这个人用了多少次"，与库无关），
    # `--store` / `--data-dir` / `--embedding` 一个都不该有。默认模式对**任何登录者**开放
    # （普通用户最需要"我今天还剩几次"）；`--all` / `--principal` 才是 admin 的 opt-in。
    p_quota = sub.add_parser(
        "mm-quota",
        help="读配额账：默认看**自己的**（任何登录者）；--all / --principal 仅 admin",
        description="读 `quota` 表的两本账：命令次数（**会拒绝**：日 / 月阈值从 `config` 读）\n"
                    "与 raw 字节（**只记账、不拒绝**，`D-60 ①`）。\n\n"
                    "默认列出**自己的**行（谁都能用）；admin 的两个 opt-in：`--all` 列所有\n"
                    "principal（带名字；已删账号的历史账显示 `id=N（已删）`）、\n"
                    "`--principal NAME` 只列一个人。\n\n"
                    "列：`who / book / day / used_cmds / used_bytes`；末尾汇总\n"
                    "`今日次 X/500 · 本月 Y/10000`（阈值从 `config` 读，与拒绝点同源）。\n"
                    "`--all` 时**每人一行**汇总——阈值是**每人**的。\n\n"
                    "**只读**：不记账、不 commit（记账点是转申请那一刻与抓取完成之后）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_quota.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_quota.add_argument("--json", action="store_true",
                              help="整份输出成一个 JSON（command + 这个命令的读数；与人类表格同一份，不套二层信封）")
    p_quota.add_argument("--all", action="store_true",
                         help="列**所有** principal 的配额行（仅 admin；每人一行汇总）")
    p_quota.add_argument("--principal", default=None, metavar="NAME|ID",
                         help="只列这一个人的配额行（仅 admin；名字或 id）")
    p_quota.set_defaults(handler=_cmd_mm_quota)


def _register_relational_parsers(sub: argparse._SubParsersAction) -> None:
    """`mm-relational`（**不带向量条件**的关系读写面）：解析器 + 筛选类参数。"""

    # ── 线 6 / 子项目 0：`mm-relational`（**不带向量条件**的关系读写面）──
    #
    # 挂 `--store`（必填：要开多模型库读行段）与 `--app-db`（**可选**：只有 `--workspace`
    # 的权限判定需要身份）；**没有** `--embedding`（一个向量都不读）、**没有** `--data-dir`
    # （那是 doc 库的库域）。R7 的落点：`--store` 或 `--app-db` 之一 —— 这里 `--store` 必填。
    p_relational = sub.add_parser(
        "mm-relational",
        help="**不带向量条件**的关系读写面：按主码查 / 列出实体 / **集合查询**（时间窗 / 谓词 / 宽表 / 投影 / JSON）",
        description="多模型库里的**纯关系**读命令（与 `mm-query` 的混合检索并列，互不替代）。\n"
                    "`mm-query` / `mm-hybrid` 的三个条件全部必填，而\"列出一个人的所有回答\""
                    "这类事\n今天没有命令能做——本命令补的就是它，且**一个向量都不读**"
                    "（唯一例外是 `--statement` 收到一条\n自己带 `SIMILAR`/`VECTOR` 的语句："
                    "那时它就是在要向量，走的是 `mm-query` 那条管道）。\n\n"
                    "`--id` 单条：输出该实体的**全部列**，退 **0**；库里没有活行 ⇒ 退 **1**\n"
                    "（数据没有 ≠ 参数错）。\n"
                    "列表模式：`--limit`（缺省 50，`0` = 只数不列）、`--offset`（缺省 0）、\n"
                    "`--order 列`（可重复，`-` 前缀 = 降序；`voteup` 是 `voteup_count` 的"
                    "既有别名）。\n"
                    "**只列活行**（墓碑不出现）；`--offset` 越界是空表 + 退 0（合法状态）。\n\n"
                    "**集合查询的五个维度**（D-95）：\n"
                    "  `--kind K [K …]`      多值 = 跨类（≤6；每行的类记在 `kind` 列里）\n"
                    "  `--where 谓词`        `predicate.parse` 原文；裸列名在唯一时自动限定\n"
                    "  `--since/--until`     **Asia/Shanghai 自然日、含首含尾**，打 `created_at`\n"
                    "  `--join 本表:本列=对端表:对端列`  宽表（连接键走主码快路径）\n"
                    "  `--select 列[, 列…]`   投影；写明了 `kind.列` 时别的类那一格是 `∅`\n"
                    "  `--json`              整份可解析（`query/window/columns/rows/readings`）\n"
                    "  `--statement 语句` / `--file`   与 `mm-query` **同一编译产物**\n\n"
                    "**能用 `--where` / `--since` 的 kind**：user / question / answer / "
                    "article / pin / comment——这六个在 `relational/schema.py` 里都有表与"
                    "索引声明（`comment` 的那张 `comments` 表 2026-10-02 就在，桥到\n"
                    "`executor.RELATIONAL_TABLES` 是 2026-11-17 补上的）。唯一没有关系"
                    "投影的是 `follow`（它是边，spec §3.2）：带条件 ⇒ **3** 并列出能用"
                    "条件的那几个 + 替代写法（`mm-agg --where` 在内存里判条件）；\n"
                    "不静默返回一份没套条件的行。\n"
                    "过滤打的是**声明列**：`--author TOKEN` ⇒ `author_id`（那里存的是 "
                    "**32 位 hex 主码**，\n`url_token` 由本命令解析成那个主码——两种写法"
                    "是同一个过滤）、`--min-voteup N` ⇒ `voteup_count >= N`。\n"
                    "**kind 没有那一列 ⇒ 3 并列出可用过滤**——静默忽略会给出**假读数**。\n"
                    "`--kind` 不认识 ⇒ 3（消息里列出这个库有的是哪些）。\n\n"
                    "**空结果分三种**（措辞不同，退 0）：这一类在这个库里 0 行 / 窗口内 0 行 /\n"
                    "谓词筛掉了全部——第三种会把筛掉的行数印出来。\n\n"
                    "`--workspace WS_ID` ⇒ 只在该区成员集内（给了才生效；权限同 "
                    "`mm-query --workspace`）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_relational.add_argument("--store", required=True,
                              help="多模型库目录（row 段与 schema 都在这里；没有默认值——"
                                   "默认一个目录就是替用户猜看哪个库）")
    p_relational.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_relational.add_argument("--kind", action="append", nargs="+", default=None, metavar="KIND",
                              help="实体类型（可多个 = 跨类；合法集来自库的 schema.json；"
                                   "不认识 ⇒ 3）")
    p_relational.add_argument("--id", default=None, metavar="SRC_ID",
                              help="单条模式：按主码查一个实体并输出它的全部列（没有活行 ⇒ 1）")
    p_relational.add_argument("--author", default=None, metavar="TOKEN",
                              help="只列 author_id == TOKEN 的行。TOKEN 收**32 位 hex 主码**"
                                   "（`author_id` 存的就是它，D-76），也收**主页标识 "
                                   "url_token**（本命令解析成主码，两种写法是同一个过滤）")
    p_relational.add_argument("--min-voteup", type=int, default=None, metavar="N",
                              help="只列 voteup_count >= N 的行（**含等号**）")
    p_relational.add_argument("--where", default=None, metavar="谓词",
                              help="谓词（`predicate.parse` 的原文，如 `voteup_count > 100`；"
                                   "裸列名在唯一时自动限定，歧义 ⇒ 3）。**哪些 kind 能用**："
                                   "有关系表的六个——user / question / answer / article / pin / "
                                   "comment（这张单子由 `relational.executor.RELATIONAL_TABLES` "
                                   "算出来）；`follow` 是边、没有关系投影，带条件 ⇒ **3** 并给"
                                   "替代写法，不静默返回一份没套条件的行")
    p_relational.add_argument("--since", default=None, metavar="YYYY-MM-DD",
                              help="时间窗下界（**Asia/Shanghai 自然日、含首含尾**，打 created_at）")
    p_relational.add_argument("--until", default=None, metavar="YYYY-MM-DD",
                              help="时间窗上界（含这一整天；`--since` 晚于它 ⇒ 3）")
    p_relational.add_argument("--select", action="append", default=None, metavar="列[, 列…]",
                              help="投影（可重复、可逗号分隔；列名写 `kind.列` 或唯一的裸列名）")
    p_relational.add_argument("--join", action="append", default=None,
                              metavar="本表:本列=对端表:对端列",
                              help="宽表连接（可重复；也收 `对端表:对端列:本表列` 的三段式）。"
                                   "`--kind` 必须是单值（宽表的 base 是一张表）")
    p_relational.add_argument("--json", action="store_true",
                              help="整份输出成一个 JSON（`query/window/columns/rows/readings`）")
    p_relational.add_argument("--statement", default=None, metavar="语句",
                              help="语句形态（与 `mm-query` **同一编译产物**：两条命令输出"
                                   "逐字节相同）。与过滤旗标互斥 ⇒ 3")
    p_relational.add_argument("--file", dest="statement_file", default=None, metavar="PATH",
                              help="从文件读一条语句（`--statement` 的另一种给法）")
    p_relational.add_argument("--limit", type=int, default=50, metavar="N",
                              help="最多列几行（缺省 50；`0` = 只数不列；上限 "
                                   f"{RELATIONAL_MAX_ROWS}，超了 ⇒ 3）")
    p_relational.add_argument("--offset", type=int, default=0, metavar="N",
                              help="跳过前 N 行（缺省 0；越界 ⇒ 空表 + 退 0）")
    _add_relational_extra_args(p_relational)


def _add_relational_extra_args(p_relational: argparse.ArgumentParser) -> None:
    """`mm-relational` 的第二段参数：随机 / 缺陷 / 排序 / 区 / 制品行源。"""

    p_relational.add_argument("--random", type=int, default=None, metavar="N",
                              help="**随机取 N 条**（N-07）：先按 --where/--workspace/--from "
                                   "筛，再随机取 N，再由 --order 决定显示顺序。与 --limit 无关"
                                   "（`--random 50 --limit 10` = 取 50 条、显示前 10）")
    p_relational.add_argument("--defect", action="append", default=None, metavar="CODE",
                              help="只要**有缺陷**的行（N-05，可重复 = 与）：`no_vector`"
                                   "（可向量化却没活向量）/ `dangling`（任一外键悬空）/"
                                   "`multi_version`（被改过的键）；逐列可写 "
                                   "`dangling:answer.author_id`。判据与 `mm-info` 的「缺陷：」"
                                   "那一行**同一个函数**")
    p_relational.add_argument("--random-seed", dest="random_seed", type=int, default=None,
                              metavar="SEED",
                              help=f"随机种子（缺省写死 {20261114} ⇒ 同一份库同一组参数两次跑"
                                   "逐行相同；要另一个样本就换一个种子）")
    p_relational.add_argument("--order", action="append", default=None, metavar="列",
                              help="排序键（可重复，先写的优先；`-` 前缀 = 降序，"
                                   "负值要写成 `--order=-voteup`——裸写会被 argparse 当成选项）。"
                                   "缺省 `src_id`；`voteup` 是 `voteup_count` 的别名")
    p_relational.add_argument("--workspace", default=None, metavar="WS_ID",
                              help="只在该区成员集内（**给了才生效**；不给 = 全库。"
                                   "权限与 `mm-query --workspace` 同一套）")
    # D-01 的第一个制品口（M1/C1）：`--into` 是**加性**的——不给它时本命令的每一行输出
    # 都与加它之前逐字节相同（判据 `tests/test_result.py` 的第一条钉这一件）。
    p_relational.add_argument("--into", default=None, metavar="NAME",
                              help="把这批行写成一个制品：`<store>/.results/<NAME>.jsonl`"
                                   " + 同名的出处文件（manifest）。"
                                   "写的是**本页**（受 --limit/--offset 约束），不是整表；"
                                   "已存在 ⇒ 3（加 --force 覆盖）")
    p_relational.add_argument("--force", action="store_true",
                              help="制品已存在时覆盖它（只替换本命令写的那两个文件）")
    p_relational.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                              help="把一份制品换成**行源**：这批行就是这一次的全部行"
                                   "（不是加一个过滤条件）。与 `--workspace` / `--join` /"
                                   " `--since` / `--until` / `--among` 不能同时给")
    p_relational.add_argument("--event", default=None, metavar="E-001",
                              help="只看**已签字事件**的成员（T-12）：与 `--workspace` / "
                                   "`--among` 取交；与 `--from` 互斥（都是行源）。"
                                   "未知 / 候选 / 已撤回的号 ⇒ 3")
    p_relational.add_argument("--among", default=None, metavar="NAME",
                              help="**键集约束**：只保留 `--among-via` 那一列的值落在该制品"
                                   "键集里的行（空集 ⇒ 0 行，不是不过滤）。行仍然来自库里")
    p_relational.add_argument("--among-via", dest="among_via", default=None, metavar="列",
                              help="哪一列去对键集（不给 = 对**主码** src_id）")
    p_relational.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                              help="`--from` 时接受『制品是在旧版本上算的』（默认 ⇒ 3）")
    p_relational.set_defaults(handler=_cmd_mm_relational)


def _register_vector_parser(sub: argparse._SubParsersAction) -> None:
    """`mm-vector`（**纯向量 top-k**：不需要任何图条件）。"""

    # ── 线 6 / 子项目 0.5：`mm-vector`（**纯向量 top-k**：不需要任何图条件）──
    #
    # 挂 `--store`（必填：向量投影在库里）与 `--app-db`（可选：只有 `--workspace` 的
    # 权限判定需要身份）；**有** `--embedding`（`--similar` 要模型、`--vector` 不要），
    # **没有** `--data-dir`（那是 doc 库的库域）。`--similar` / `--vector` 的二选一
    # 在 handler 里判：argparse 的互斥组对"都不给"没有话说，而"都不给"同样要 3。
    p_vector = sub.add_parser(
        "mm-vector",
        help="**纯向量 top-k**：全库最像这句话的 N 条（不需要任何图条件）",
        description="多模型库里的**纯向量**读命令：按相似度取前 N 条实体。\n"
                    "`mm-query` / `mm-hybrid` 的三个条件全部必填（那是混合查询的定义），\n"
                    "而\"全库最像这句话的 10 条\"今天没有命令能做——本命令补的就是它。\n\n"
                    "向量来源**恰好一个**：`--similar TEXT`（要 `--embedding` 算向量）\n"
                    "或 `--vector \"0.1, 0.2, …\"`（直接给，**不需要模型**）。两个都给 /\n"
                    "都不给 ⇒ 3。**没有模型却给 `--similar` ⇒ 3**——绝不静默降级成 hash\n"
                    "（换一个模型就是换一个向量空间，分数会全变而不报错）。\n\n"
                    "`--kind` 可选：给了只在该 kind 内；不给 ⇒ **跨全部 kind**（输出带\n"
                    "`kind` 列）。`-k` 缺省 10；`-k 0` = 只数不列。\n"
                    "只返回**活行**（墓碑与已删实体不出现）。\n\n"
                    "`--all`：**不按相似度排序**，投影**作用域内全部活行**（让分布视图把\n"
                    "每条语料都画出来）。只对投影有意义 ⇒ 必须与 `--project 2` 一起给；\n"
                    "与 `--similar` / `--vector` / `-k` 互斥（四条都 ⇒ 3）。它不需要\n"
                    "`--embedding`（一条文本都不编码，也就没有降级成 hash 这回事）。\n\n"
                    "`--workspace WS_ID` **给了才生效**（不套当前区）：权限同 "
                    "`mm-query --workspace`；\n过滤在 top-k **之后**（`D-54`）⇒ 区内成员"
                    "若不在全库 top-k 里会看不到，输出里有一行提示。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_vector.add_argument("--store", required=True,
                          help="多模型库目录（向量投影与 schema 都在这里；没有默认值")
    p_vector.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_vector.add_argument("--similar", default=None, metavar="TEXT",
                          help="按文本算查询向量（**需要** --embedding；与 --vector 二选一）")
    p_vector.add_argument("--vector", default=None, metavar="\"0.1, 0.2, …\"",
                          help="直接给查询向量（**不需要模型**；维度必须与库一致）")
    p_vector.add_argument("--kind", default=None, metavar="KIND",
                          help="只在这个 kind 内检索（不给 = 跨全部 kind；不认识 ⇒ 3）")
    p_vector.add_argument("--all", dest="all_rows", action="store_true",
                          help="**不按相似度排序**，投影**作用域内全部活行**（受 --workspace / "
                               "--kind 约束）。只对投影有意义 ⇒ 必须与 `--project 2` 一起给；"
                               "与 --similar / --vector / -k 互斥（都 ⇒ 3）。不需要 --embedding")
    p_vector.add_argument("-k", type=int, default=10, metavar="N",
                          action=_ExplicitIntAction,
                          help="取前 N 条（缺省 10；`0` = 只数不列；负数 ⇒ 3；与 --all 冲突）")
    p_vector.add_argument("--workspace", default=None, metavar="WS_ID",
                          help="只在该区成员集内（**给了才生效**；过滤在 top-k 之后）")
    p_vector.add_argument("--project", type=int, default=None, choices=[2], metavar="2",
                          help="把**这次结果的这批向量**投影到 2 维（PCA，手写；坐标是合成列 "
                               "px / py）。符号确定（绝对值最大的分量取正）⇒ 两次跑同号；"
                               "样本 < 2 ⇒ 3；解释方差 < 5%% 照给坐标但标 低可信。与 --select 互斥")
    p_vector.add_argument("--select", action="append", default=None, metavar="列[, 列…]",
                          help="投影（可重复、可逗号分隔）：score / kind / src_id / 摘要 / "
                               "任一声明列。缺省仍是 `score,kind,src_id,摘要`（逐字节不变）")
    p_vector.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                          help="`--from` 的制品是在更早一版上算的也认下")
    p_vector.add_argument("--from", dest="from_result", default=None, metavar="NAME",
                          help="候选池换成一份制品：只在这些键上排名（不是全库 top-k）")
    p_vector.add_argument("--into", default=None, metavar="NAME",
                          help="把结果写成一个制品（`score` 是合成列；列集 = `--select`）")
    p_vector.add_argument("--force", action="store_true", help="制品已存在时覆盖它")
    p_vector.add_argument("--embedding", choices=["hash", "bge"], default=None,
                          help="算 `--similar` 用的模型（缺省不加载；给了就与库记录校验）")
    p_vector.set_defaults(handler=_cmd_mm_vector, k_given=False)


def _register_graph_parser(sub: argparse._SubParsersAction) -> None:
    """`mm-graph`（**多跳**：BFS 分层 / 最短路）。"""

    # ── 线 6 / 子项目 0.5：`mm-graph`（**多跳**：BFS 分层 / 最短路）──
    #
    # 挂 `--store`（必填：边段在库里）与 `--app-db`（可选：登录门用它定位 session）；
    # **没有** `--embedding`（一个向量都不读）、**没有** `--data-dir`（那是 doc 库的库域）。
    # `--from` / `--path` 的二选一与参数成对都在 handler 里判（argparse 的互斥组对
    # "都不给"没有话说，而"都不给"同样要 3）。
    p_graph = sub.add_parser(
        "mm-graph",
        help="多跳图查询：BFS **最短距离分层**（--seed/--hops）或最短路（--path/--max-depth）",
        description="多模型库里的**图**读命令：多跳遍历（`mm-*` 到今天为止只有一跳的\n"
                    "`out_neighbors` / `in_neighbors`）。\n\n"
                    "分层：`--seed TOKEN --hops N` ⇒ 按**最短距离恰好 k** 分层（一个节点\n"
                    "只属于一层；不是\"恰好 k 步可达\"——后者会让同一节点出现在多层里，\n"
                    "真数据上两者差 1,145 个节点）。\n"
                    "最短路：`--path A B --max-depth N` ⇒ 一条最短路径；没有路径 ⇒ 退 0\n"
                    "并打印「在 N 跳内没有路径」（合法结果，不是错误）。\n\n"
                    "`TOKEN` 是**人能读的 `url_token`**（与 `FOLLOWING` 同口径；装载器\n"
                    "schema 的 `user` 主码是 hex，所以先按主码、再按 `url_token` 解析）。\n"
                    "`--direction out|in|both`（缺省 out = 关注方向）、`--relation follow`。\n"
                    "`--hops` / `--max-depth` 上限 **6**、负数 ⇒ 3；`0` = 只有起点自己。\n\n"
                    "**只读**：不写审计、不 commit、不建段（读命令不写审计，`D-59 ⑧`）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_graph.add_argument("--store", required=True,
                         help="多模型库目录（边段与 schema 都在这里；没有默认值）")
    p_graph.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_graph.add_argument("--seed", dest="from_token", default=None, metavar="TOKEN",
                         help="分层模式的起点（**url_token**，与 FOLLOWING 同口径）。"
                              "旧写法 `--from TOKEN` 已改名（`--from` 留给『制品当行源』）")
    #: 旧名（D-01 的三词分家，2026-11-14）：`--from` 让位给"一份制品当行源"。
    #: **不隐藏成 unrecognized**：那样读起来像"你打错了"，而真因是参数改名了。
    #: 这里收下它、在 handler 里说清怎么改（退出码仍是 3）。
    p_graph.add_argument("--from", dest="from_alias", default=None, metavar="TOKEN",
                         help=argparse.SUPPRESS)
    p_graph.add_argument("--hops", type=int, default=None, metavar="N",
                         help="分层模式跳几跳（0 = 只有起点；上限 6；必须与 --seed 成对）")
    p_graph.add_argument("--path", nargs=2, default=None, metavar=("A", "B"),
                         help="最短路模式的两个端点（TOKEN；必须与 --max-depth 成对）")
    p_graph.add_argument("--max-depth", type=int, default=None, metavar="N",
                         help="最短路允许的最大跳数（0 = 只有 A == B 才有路；上限 6）")
    p_graph.add_argument("--relation", default="follow", metavar="RELATION",
                         help="边的关系名（缺省 follow；今天只有这一种）")
    p_graph.add_argument("--direction", choices=("out", "in", "both"), default="out",
                         help="遍历方向：out（关注，缺省）/ in（粉丝）/ both（无向）")
    p_graph.add_argument("--allow-stale", dest="allow_stale", action="store_true",
                         help="`--among` 的制品是在更早一版上算的也认下")
    p_graph.add_argument("--among", default=None, metavar="NAME",
                         help="第三种模式：只返回**两端都在**这份制品键集里的边（诱导子图）。"
                              "0 行是合法结果（集合里没有边），不是错误")
    p_graph.add_argument("--workspace", default=None, metavar="WS_ID",
                         help="只在**区内**走图：语义是「**两端都在区里**」"
                              "（`follow` 是边、不进工作区，所以不是「边是成员」）。"
                              "区锚不参与：图不是版本化的")
    p_graph.add_argument("--json", action="store_true",
                         help="只输出一行 JSON（分层给 `layers`，最短路给 `path`）")
    p_graph.add_argument("--into", default=None, metavar="NAME",
                         help="把结果写成一个制品（`origin=rows`，列 `url_token` + 合成列 `hop`）；"
                              "它随后能被 `mm-relational --from` 当行源吃")
    p_graph.add_argument("--force", action="store_true", help="制品已存在时覆盖它")
    p_graph.set_defaults(handler=_cmd_mm_graph)


def _register_artifact_parser(sub: argparse._SubParsersAction) -> None:
    """制品（本文件里唯一一段）：mm-snapshot。"""

    # ── 子项目 1.5：`mm-snapshot`（整库冷备）──
    #
    # 挂 `--store`（必填：要备份的库）与 `--app-db`（可选：登录门用它定位 session）；
    # **没有** `--embedding`（只拷盘上已提交的字节，一个向量都不读）、**没有**
    # `--data-dir`（那是 doc 库的库域）。`--out` 的判空与"目标与源的关系"四道闸都在
    # handler 里、且排在开库之前（见 `_cmd_mm_snapshot` 的 docstring）。
    p_snapshot = sub.add_parser(
        "mm-snapshot",
        help="整库冷备：把当前已提交状态拷成一个独立、可直接打开的库目录",
        description="多模型库的**整库冷备**：把当前已提交状态复制成一个独立目录，\n"
                    "重开它就是一份可查询的库（`head` / `next_seq` / 各 kind 活行全一致）。\n\n"
                    "库是**单进程独占锁** ⇒ 连\"停机 `cp -r`\"都不安全（拷到一半的长度\n"
                    "与 `commit.json` 对不上，开库即 `Corrupt`）。本命令是今天唯一的\n"
                    "安全备份手段：可追加文件只拷**已提交那一段**、`commit.json` 最后落、\n"
                    "失败不留半成品。\n\n"
                    "`--out` 不存在 ⇒ 新建；存在且**空** ⇒ 允许；存在且**非空** ⇒ 3，\n"
                    "除非给 `--force`（**先删掉**那个目录里的一切）。\n\n"
                    "`--out` 与 `--store` 同一目录 / 是源库祖先 / 在源库内部 / 是个文件\n"
                    "⇒ 3。快照目录里的 `SNAPSHOT.json` 强制 `recover=\"report\"`（禁写）——\n"
                    "**不要**删它，删了再按缺省打开会截到与活库共享 inode 的字节。\n\n"
                    "**只读**：源库一个字节都不写、不写审计。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_snapshot.add_argument("--store", required=True,
                            help="要备份的多模型库目录（没有默认值）")
    p_snapshot.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_snapshot.add_argument("--out", required=True, metavar="DIR",
                            help="快照目录（不存在则新建；非空 ⇒ 3，除非 --force）")
    p_snapshot.add_argument("--force", action="store_true",
                            help="目标非空时先**删掉**它里面的一切再快照（不可逆）")
    p_snapshot.set_defaults(handler=_cmd_mm_snapshot)


def _register_read_stats_parser(sub: argparse._SubParsersAction) -> None:
    """读面（第 3 段）：mm-stats。"""

    # ── 子项目 1.5：`mm-stats`（结构读数一次打全）──
    #
    # 挂 `--store`（必填：读数全在库里）与 `--app-db`（可选：登录门用它定位 session）；
    # **没有** `--embedding`（一个向量都不读）、**没有** `--data-dir`。`--kind` 只过滤
    # 列直方图；`--commits` / `--json` 是两段独立读数（后者是**唯一**的机器形态）。
    p_stats = sub.add_parser(
        "mm-stats",
        help="结构读数一次打全：边/节点/向量/死行/版本索引/孤儿尾巴/列直方图/提交时间",
        description="多模型库的**结构读数**：`mm-info` 那 8 行的超集。\n\n"
                    "打出来的是：库路径 / store_id / head / next_seq / 各 kind 活行 /\n"
                    "索引数 / 边数 / 节点数 / 向量行（活·死）/ 版本索引 / 孤儿尾巴 /\n"
                    "时态差异 / 每列一张直方图。\n\n"
                    "`--kind KIND` ⇒ **列直方图只列这个 kind**（其余读数是全库的；\n"
                    "不认识 ⇒ 3 并列出这个库有的是哪些）。\n"
                    "`--commits` ⇒ 追加「seq → 入库时间」，与 `mm-history` 的\n"
                    "「入库时间」列**同一格式**（`Asia/Shanghai`，带 `+08:00`）。\n"
                    "`--json` ⇒ **只有** JSON（`json.loads(stdout)` 整体可解析）；\n"
                    "默认形态只有人读的读数与 `#` 行，**没有** JSON 行。\n\n"
                    "**只读**：结构读数走拿锁的正常句柄、统计采集走 `recover=\"report\"`\n"
                    "的只读句柄（采集器会在空库上懒建空段，只读句柄不会）。\n"
                    "不写审计、不提交、不建段。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_stats.add_argument("--store", required=True,
                         help="多模型库目录（读数全在这里；没有默认值）")
    p_stats.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_stats.add_argument("--kind", default=None, metavar="KIND",
                         help="列直方图只列这个 kind（不给 = 全部 kind；不认识 ⇒ 3）")
    p_stats.add_argument("--stale", type=int, nargs="?", const=0, default=None,
                          metavar="天",
                          help="加一节**陈旧读数**（last_write_at，一次扫版本账；"
                               "分桶 30 / 90 / 365 天）。给数字 = 只数超过这么多天没写的，"
                               "数字必须是桶边界之一（否则退 3）")
    p_stats.add_argument("--commits", action="store_true",
                         help="追加「seq → 入库时间」表（与 mm-history 的入库时间同格式）")
    p_stats.add_argument("--json", action="store_true",
                         help="只输出 JSON（整份 stdout 可 json.loads；默认形态没有 JSON 行）")
    p_stats.set_defaults(handler=_cmd_mm_stats)


def _register_governance_config_parser(sub: argparse._SubParsersAction) -> None:
    """治理（第 2 段）：mm-config。"""

    # ── 子项目 1.5：`mm-config`（`app.db` 的 5 个阈值）──
    #
    # 只挂 `--app-db`：**没有** `--store`（它读写的是旁路库 `app.db` 的 `config` 表，
    # 不打开语料库——与 `mm-quota` / `mm-audit` 同一格），**没有** `--embedding`，
    # **没有** `--data-dir`。`--list` / `--set` 二选一，两个模式都**仅 admin**。
    p_config = sub.add_parser(
        "mm-config",
        help="读写 app.db 的 5 个阈值（--list / --set KEY VALUE；仅 admin）",
        description="旁路库 `app.db` 的 **5 个阈值**（`config` 表）：配额（日 / 月命令次数、\n"
                    "raw 字节）与工作区规模。\n\n"
                    "`--list` ⇒ 按声明序打 5 个键与当前值（**只读**：不写审计）。\n"
                    "`--set KEY VALUE` ⇒ 改一个（值必须是十进制整数、`0 .. 2**63-1`）；\n"
                    "写成功会在 `audit` 表记**一行**（`mm-config --set`，note 记旧值 → 新值），\n"
                    "并且与阈值**同一次提交**（要么都落、要么都不落）。\n\n"
                    "**改完立刻生效**：阈值每次从 `config` 读、不缓存 —— 所以\n"
                    "`--set quota.cmd.per_day 2` 之后第 3 次 `mm-ws-add`（转申请）就退 3。\n\n"
                    "未知键 / 坏值 / 越界 / `--list` 与 `--set` 都不给或都给 ⇒ 3；\n"
                    "**非 admin ⇒ 3 + 「权限」**（`--list` 与 `--set` 都拦）。",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p_config.add_argument("--app-db", default=None, metavar="PATH", help=_APP_DB_HELP)
    p_config.add_argument("--json", action="store_true",
                              help="整份输出成一个 JSON（command + 这个命令的读数；与人类表格同一份，不套二层信封）")
    p_config.add_argument("--list", action="store_true",
                          help="打出 5 个键与当前值（只读；仅 admin）")
    p_config.add_argument("--set", nargs=2, default=None, metavar=("KEY", "VALUE"),
                          help="改一个阈值（值必须是十进制整数；仅 admin）")
    p_config.set_defaults(handler=_cmd_mm_config)


def _build_parser() -> argparse.ArgumentParser:
    parser = _LayeredArgumentParser(
        prog="sentidb",
        description="SentiDB：舆情事件分析向量数据库（导入 / 查看 / 检索 / 混合查询 / 事件 / 重建）",
        epilog=(
            "关于 --embedding（默认 hash）：**必须**指定它的是 mm-query / mm-hybrid / "
            "mm-vector --similar / mm-import 四条路——"
            "它们都要把文本编码成向量（mm-query 与 mm-hybrid 即使"
            "给了 WHERE / --where 也照样要：谓词只决定在哪些文档里搜；mm-vector 的 --vector 那条路"
            "不要模型，所以它的 --embedding 是可选的）；"
            "mm-history / mm-account / "
            "mm-workspace / mm-ws-add / mm-ws-remove / mm-request / mm-info / "
            "mm-audit / mm-quota / mm-relational / mm-graph / mm-graph-stats / "
            "mm-event-sign / mm-event-list / mm-event / mm-batch / mm-crawl / "
            "mm-snapshot / mm-restore / mm-ui / "
            "mm-stats / "
            "mm-config / mm-corpus-add / mm-corpus-update / mm-corpus-delete / "
            "mm-status / mm-version / mm-verify / mm-rebuild / mm-compact / "
            "mm-agg / mm-profile / mm-repro / mm-rekey / "
            "mm-events / mm-timeline / mm-explain / "
            "mm-login / mm-logout 的参数表里"
            "根本没有它：它们完全靠**盘上已存的数据**干活——"
            "mm-history 只读版本账与 commits.log（**一个向量都不读**）；"
            "mm-info 只读提交点与行段（库路径 / head / next_seq / 各 kind 活行数 / 索引数），"
            "同样一个向量都不读；"
            "mm-snapshot 只拷盘上**已提交**的字节（整库冷备：拷成一个独立、可直接打开的"
            "库目录），一个向量都不读；**但会写一条审计**——它在 `GOVERNANCE_COMMANDS`"
            "（`mm-rebuild` / `mm-compact` / `mm-snapshot` / `mm-import`）里，那个集合的"
            "共同点是「会改动或复制盘上的东西」，快照正在复制已提交字节；"
            "mm-stats 读的是同一批结构读数（`mm-info` 的超集：边 / 节点 / 向量行与死行 / "
            "版本索引 / 孤儿尾巴 / 时态差异 / 每列一张直方图），同样一个向量都不读；"
            "mm-config 只读写旁路库 `app.db` 的 `config` 表（5 个阈值），连语料库都不打开；"
            "mm-audit 只读旁路库 `app.db` 的 `audit` 表（谁在什么时候做了什么），"
            "一个向量都不读、也**不写审计**（读命令不写审计，D-59 ⑧）；"
            "mm-quota 只读旁路库 `app.db` 的 `quota` 表（命令次数与 raw 字节两本账），"
            "同样一个向量都不读——它的汇总额度与「转申请」那条拒绝点读的是**同一处** "
            "`config`（日 / 月阈值），所以调了阈值立刻反映；"
            "mm-account 只写旁路库 `app.db`，连语料库都不打开；mm-workspace 同样只动 "
            "`app.db`（工作区与当前区），一个向量都不读；"
            "mm-ws-add / mm-ws-remove 只动 `app.db` 的 `member` / `request`（工作区成员行与"
            "申请行），语料库只被**读** head 与'有没有这个实体'；mm-request 的审批把抓取结果"
            "的**行投影与向量投影在同一个提交点**写进语料（模型按库记录的那个建），"
            "mm-corpus-add / mm-corpus-update 是同一份实现（`_corpus_fetch_and_ingest`），"
            "mm-corpus-delete 只写墓碑（user 走 K1–K6 级联、其余走 `delete_many`）——"
            "三条语料命令都不**读**向量；"
            "mm-login / mm-logout 只碰 `<app-db 目录>/.sentidb/` 下的凭据文件"
            "（每 principal 一个，登录写、登出删；login 要 --store 是为了算 store_id，"
            "不代表它读语料）。\n"
            "mm-hybrid 是线 5（多模型引擎）的门面：只有 --store 一个库，三个投影同属一个库、"
            "同一个提交点，**所以它没有 --content-ids 那座桥**（那正是线 5 的全部主张，"
            "spec §4.5）；关系条件也简化成 --follower / --min-voteup 两个值。"
            "它的 --explain 照样要 --embedding（计划会校验一遍查询向量），"
            "--verify 跑一遍 I-MODEL 校验。\n"
            "mm-history 是线 6 的版本序列子命令（`HISTORY OF <key>`）：每条一版，报出 seq、"
            "内容摘要（payload 的 sha256 与字节数，**不吐正文**）、墓碑状态与三时间轴；"
            "它只读版本账与 commits.log 的入库时间，**不读向量、没有 --embedding**。\n"
            "mm-status / mm-version 是它的两条**只读**邻居：status 是一批 key 的预检"
            "（在库 / 墓碑 / 在不在给定区 / 还在哪些区 / 版本数；**「库里没有」是 rc=0 的答案**，"
            "因为预检报错就等于按钮无法先说话），version 是某一刻**可见**的那一版的列值"
            "与**与上一版的差异**（缺省时刻 = head）。两条都只读版本账与行段、"
            "一个向量都不读、**不写审计**。\n"
            "mm-agg / mm-profile / mm-repro 是研究工作面的三条**只读**命令：agg 按 `--by` "
            "分组、`--measure` 至多三个度量（每个数都带分母、缺失与零值的口径）；"
            "profile 给这个库的「可问性」与缺口码（缺席第一次有了名字）；"
            "repro 给一份产出物写档案、`--check` 拿回来核对（只读库、只写产物旁边的档案）。"
            "mm-export 把一次取数交付成**三件能互相印证的产物**（数据文件 + codebook.csv + "
            "manifest.json），它的参数表里**有** `--embedding`——但只有 `--from-query` "
            "那条路用到（整表 / 名单不需要模型）。\n"
            "**带 mm- 前缀的命令一律要求登录**（spec §1.1）：身份从 `--app-db` 目录下的 "
            "`.sentidb/<principal_id>.session` 解析，所以四十四条 mm-* 的参数表里都有 `--app-db`"
            "（要语料的还带 `--store`），**都没有** `--data-dir`。唯一免登录的是 "
            "`mm-account --init`（引导；仅空表时可用）；`mm-login` / `mm-logout` 是身份机制"
            "本身，也不经过那道门。\n"
            "退出码：0 成功；1 参数或数据错误（兜底）；2 库被别的进程占着（可重试）；"
            "3 命令行用法错误（重试无用）；4 库损坏；5 格式不认识（旧库/旧索引/"
            "盘不提供可靠文件锁，报错里带处置指引）。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # ⚠️ `parser_class` 必须显式给：`add_subparsers()` 缺省**继承调用者自己的类**——
    # 顶层是 `_LayeredArgumentParser`，子解析器就会跟着继承，于是它们的 `--help` 也会被
    # 四层重排（那些有位置参数的子命令会被拆坏）。分层**只对顶层**生效，所以这里把
    # 子解析器钉回普通 `ArgumentParser`。
    sub = parser.add_subparsers(dest="command", metavar="<子命令>",
                                parser_class=argparse.ArgumentParser)

    # 迁移那七条新命令住在 `sentidb/mmcmd/`（一条命令一个模块）：多个作者并发时
    # 不必改这个文件。它们**在本文件所有既有命令注册完之后**才注册，
    # 所以既有 41 条的顺序与 `--help` 排版都不受影响。
    from sentidb import mmcmd
    mmcmd.register_all(sub)

    # 四节分块的注册入口：**调用顺序 = 拆之前的注册顺序**（见上面那段说明）。
    _register_read_query_parsers(sub)
    _register_governance_parsers(sub)
    _register_read_report_parsers(sub)
    _register_artifact_parser(sub)
    _register_read_stats_parser(sub)
    _register_governance_config_parser(sub)

    return parser


def _check_args(args: argparse.Namespace) -> None:
    """在动手之前把"参数不合理"拦下来——它们都属于参数错误（退出码 1）。

    ⚠️ `mm-*` 的 `--store` 存在性**不在这里**：它在 `_open_mm_store` 开头（**所有
    `--store` 必填的 `mm-*` 共用的唯一一处**；哪几条必填由参数表算出来，判据是
    `tests/test_authz.py` 的逐行命令表）。**码仍是本函数这一档的 1**（`ValueError`）：
    路径不存在是**数据状态**，与 doc 库 `--data-dir` 不存在同一档（D-52）；未登录时门在
    更前面、落 3。本函数对 `mm-history` 只剩 `--as-of` 的取值校验。
    """
    command = args.command
    if command == "mm-history":
        if args.as_of is not None and args.as_of < 0:
            raise ValueError(f"--as-of 必须为 ≥0 的整数，收到 {args.as_of}")


def _parse_args(parser: argparse.ArgumentParser,
                argv: list[str] | None) -> argparse.Namespace:
    """解析参数：把 argparse 的 `SystemExit` **归一**（0 放行、非 0 一律 `UsageError`）。

    为什么必须归一：argparse 用 `SystemExit(2)` 表示"用法错误"，而**2 在码表里是
    `BUSY`**（"库被别人占着，等会儿重试"）。原样放出去，上层脚本会把一个**语法错误**
    当成"忙"——重试多少次都不会成功。本函数只做**归类**，不改 argparse 的内部常量
    （改不动也不该改：它自己的用法提示是按 2 走的约定）。

    **不是"其余原样"**：除了 0 之外，任何非 0 的码（argparse 今天只发 2，但这里不假设
    它将来只发 2）都归成 `UsageError`——用法错误只有一档，`3`。

    `--help` 走的是 `SystemExit(0)`＋argparse 已经把帮助打到 stdout：那是**正常退出**，
    必须原样放行成 0，绝不能连 0 一起转成用法错误（否则 `sentidb --help` 会开始"失败"）。
    """
    try:
        return parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_ERROR
        if code == EXIT_OK:
            raise                                   # `--help`：正常退出
        raise UsageError("命令行参数有误（上面那条提示由 argparse 给出）") from None


def _report_usage_error(exc: UsageError, *, emit: bool = True) -> int:
    """用法错误的**唯一出口**：一句话到 stderr，退出码取码表里的 `EXIT_USAGE`。"""
    print(f"用法错误：{exc}", file=sys.stderr)
    return EXIT_USAGE


def _report_error(exc: BaseException) -> int:
    """**异常 → 退出码**的**唯一映射处**（`cli.main` 收口时用的就是这一份）。

    `UsageError` 不在这里：它走 `_report_usage_error`（parse 阶段就要用，且文案前缀
    是「用法错误：」）。其余五档按类型分，**顺序是承重的**——`Busy` / `DataDirBusy` /
    `Corrupt` / `UnsupportedFormat` 全是 `ValueError` 或 `RuntimeError` 的子类，
    所以"先窄后宽"：先判 2/4/5，最后的兜底才是 1。

    * 2（`EXIT_BUSY`）：库被另一个活着的进程占着。锁模块抛内部的 `DataDirBusy`，
      多模型库转抛公开的 `Busy`（Z10）——两个名字**今天没有可观察差异**（同一句话、
      同一个码），合成一条；按族分化话术是将来才可能有的需求，不是今天的必要性。
    * 4（`EXIT_CORRUPT`）：盘上的字节坏了。话术是「库损坏：…」，与 1 的区别是**处置**
      （报修/从快照恢复，而不是"改改参数重跑"）。
    * 5（`EXIT_UNSUPPORTED`）：旧库/旧索引/盘不提供可靠文件锁；消息里自带重建或换盘
      的指引，同样**重试无用**。
    * 1（`EXIT_ERROR`）：其余参数/数据错误（**兜底**）。
    """
    if isinstance(exc, (Busy, DataDirBusy)):
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_BUSY
    if isinstance(exc, Corrupt):
        print(f"库损坏：{exc}", file=sys.stderr)
        return EXIT_CORRUPT
    if isinstance(exc, UnsupportedFormat):
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_UNSUPPORTED
    print(f"错误：{exc}", file=sys.stderr)
    return EXIT_ERROR


#: 值**可以以 `-` 开头**的那几个选项（`--order=-col` 是"降序"的写法）。
#: argparse 把 `--order -col` 里的 `-col` 当**选项**（它的标准行为），于是报
#: "expected one argument"——那句提示**没有告诉用户要加等号**。这里在解析之前把这种
#: 形态粘成 `--order=-col`：比"在 `_check_args` 里再猜一遍"便宜，也不会误伤真正的选项
#: （只处理紧跟在这几个选项后面的那一个 token）。
_NEGATIVE_VALUE_OPTIONS = ("--order",)


def _glue_negative_values(argv: list[str]) -> list[str]:
    """`["--order", "-col"]` → `["--order=-col"]`（只动 `_NEGATIVE_VALUE_OPTIONS` 后面的那个）。"""
    glued: list[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if (token in _NEGATIVE_VALUE_OPTIONS and index + 1 < len(argv)
                and argv[index + 1].startswith("-") and argv[index + 1] != "-"
                and not argv[index + 1].startswith("--")):
            glued.append(f"{token}={argv[index + 1]}")
            index += 2
            continue
        glued.append(token)
        index += 1
    return glued


def main(argv: list[str] | None = None) -> int:
    """CLI 入口，返回退出码（码表 `EXIT_*`，定义在本模块顶部；六档，出处 spec-3 §13）。

    六档：0 成功；1 参数/数据错误（兜底）；2 库被别的进程占着（可重试）；3 命令行用法
    错误（`UsageError`，含 argparse 拒收的参数与"没给子命令"）；4 **库损坏**
    （`Corrupt`）；5 **格式不认识**（`UnsupportedFormat`）。
    ⚠️ **`--store` / `--data-dir` 指向不存在的路径落 1**（D-52，两个库**同一档**：那是
    数据状态，不是写法）；**未登录**时门在最前面、落 3。两条由**前置状态**分开。

    2 这一档**对哪个库都成立**：锁模块抛内部的 `DataDirBusy`，多模型库转抛公开的
    `Busy` ⇒ `except (Busy, DataDirBusy)` 一次收两族，都落 `EXIT_BUSY`。合成一条
    **不是**"谁少了谁就退 1"——两个名字今天没有可观察差异（同一句话、同一个码），
    按族分化话术是将来才可能有的需求。

    4 与 5 各自单独一档（spec-3 §13 的"已定"）：两者都是 `ValueError` 的子类，
    落进兜底那一档就成了 1——而 1 的意思是"你给的参数/数据不对，去改"，4/5 的意思是
    "盘上的东西坏了/版本不认识，重试无用且要按指引处置"，上层据此决定报修还是重建。

    **绝不抛异常**（含 handler 里 `raise SystemExit(...)` / `parser.error(...)`）：
    `python -m sentidb.cli` 与测试都只关心这个整数，而 traceback 对使用者没有任何
    信息量（真正有用的那句话打在 stderr 上）。
    """
    parser = _build_parser()
    # --order -col：argparse 会把 -col 当选项（标准行为），报一句"expected one
    # argument"却**不说要加等号**。解析之前把它粘成 --order=-col——比在报错之后再猜
    # 一遍便宜，也不会误伤真正的选项（只动紧跟在这一个选项后面的 token）。
    argv = _glue_negative_values(list(sys.argv[1:] if argv is None else argv))
    try:
        args = _parse_args(parser, argv)
    except SystemExit as exc:
        # 走到这里的只剩 `--help`（argparse 把帮助打到 stdout 后以 0 退出）
        return exc.code if isinstance(exc.code, int) else EXIT_ERROR
    except UsageError as exc:
        return _report_usage_error(exc)

    if getattr(args, "handler", None) is None:      # 没有任何子命令
        parser.print_usage(sys.stderr)
        # **它也是用法错误**（用户没给子命令）：留在 1 就等于码表里有一个
        # **未文档化的例外**——"命令写错了"与"参数/数据不对"是两件事，前者重试无用。
        # 文案照旧点名可用子命令（只把前缀与退出码对齐到用法错误这一档）。
        return _report_usage_error(UsageError(
            # **从解析器算**，不再手抄：这份清单此前是手写的，每加一条命令都要记得改它，
            # 漏了的表现是"命令能用、提示里没有"（没有任何东西会报错）。派生之后漏项不可能再发生。
            "缺少子命令（可用：" + " / ".join(sorted(_subcommand_names(parser))) + "）"))

    try:
        # **鉴权门在分派层、排在一切预检之前**（T-d / D-50）：未登录时先看到的是
        # "先 mm-login"，不是"你语句写错了"或"store 不存在"。只覆盖 `mm-*`。
        _require_mm_login(args)
        # N-10：**停用 / 只读**在登录门之后、预检之前判——"你的账号不能做这件事"
        # 要比"你的参数写错了"更早说出口。
        _require_account_usable(args)
        _check_args(args)
        # T-19：运维面四条**仅 admin**，门排在 handler 之前（不通过就一个字节都不动库），
        # 成功后各补一条审计（`mm-account` / `mm-workspace` 那些写操作同一个口径）。
        command = _handler_command(args)
        if command in GOVERNANCE_COMMANDS:
            _require_governance_admin(args, command)
        code = args.handler(args)
        if command in GOVERNANCE_COMMANDS and code == EXIT_OK:
            _record_governance_audit(args, command)
        return code
    except SystemExit as exc:
        # handler（或它调到的 argparse 入口，如 `parser.error`）也可能以 `SystemExit`
        # 结束。**不许它原样穿出**：那会同时破坏两条契约——"只返回整数、绝不抛异常"
        # 与"退出码只许从码表里取"。0 = 正常退出；非 0 一律按用法错误处理：argparse 的
        # `parser.error` 打的就是"用法错误 ⇒ 2"那一档，原样穿出会被上层读成 BUSY。
        raw = exc.code
        if isinstance(raw, int):
            if raw == EXIT_OK:
                return EXIT_OK
            detail = f"退出码 {raw}"
        elif raw is None:
            detail = "没有退出码"
        else:
            # `raise SystemExit("消息")`：码就是那句消息。**不许吞掉它**——原消息是
            # 用户唯一能看到的诊断，换成一句"退出码 1"等于把原因扔了。
            detail = str(raw)
        return _report_usage_error(
            UsageError(f"命令提前结束（{detail}），按用法错误处理"))
    except UsageError as exc:
        if _json_enabled(args):
            # **业务失败**（配额不足 / 申请不存在 / 规模超限 / 权限不足）也出 JSON：
            # 那是**结果**，不是**用法错误**。词汇沿用 `audit.outcome` 那三个词
            # （`ok` / `failed` / `rejected`）——不新造一套。`reason` 就是 stderr 那句
            # 原话（同一份文案，不做第二份）。退出码不变。
            _json_out(_handler_command(args) or "mm", outcome="failed",
                      reason=str(exc))
            return _report_usage_error(exc)
        # **现在就有 handler 在抛 `UsageError`**：`_cmd_mm_login`（口令不对 / 账号不存在 /
        # `--store` 不是目录 / app.db 已绑别的 store / TTL 太大）与 `_cmd_mm_logout`
        # （未登录 / 过期 / 身份不确定 / `--principal` 不存在）都发生在 handler 里，
        # 由这一条接住；后续 `mm-*` 的配额、规模、写入守卫同样走这里。
        # parse 阶段那条在上面的 `except UsageError` 里——两个出口、同一份文案与码
        # （`_report_usage_error`）。
        #
        # **删掉这一条不会"更安全"**：`UsageError` 是 `ValueError` 的子类 ⇒ 会落进下面
        # 那个兜底元组 ⇒ 退出码从 3 变成 1 ⇒ 上层把"命令写错了（重试无用）"读成
        # "参数/数据不对（去改输入）"。它承重的方式与 4/5 两档相同：**具体类型先于兜底**。
        return _report_usage_error(exc)
    except sqlite3.Error as exc:
        # **app.db 的锁竞争是一般化归一，不是逐函数**（T-b 的 R18 只归一了
        # `ensure_schema`；命令层的 app.db 操作——`_persist_ingest_progress` 的
        # `BEGIN IMMEDIATE` 就是一个——不在 `ensure_schema` 里）。放在兜底元组之前：
        # 码表的"具体类型先于兜底"在这里同样承重（`sqlite3.Error` 不是 `ValueError`
        # 的子类，漏了这条就是 Traceback）。
        message = str(exc)
        lowered = message.lower()
        if "locked" in lowered or "busy" in lowered:
            return _report_error(Busy(
                f"app.db 忙：另一个进程正握着写锁，等会儿重试（{message}）"))
        return _report_error(ValueError(f"app.db 操作失败：{message}"))
    except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
        # 其余四档的**唯一映射处**是 `_report_error`：
        # 2 / 4 / 5 / 1 在那里按类型分，分支顺序与理由见它的 docstring。
        return _report_error(exc)


if __name__ == "__main__":
    raise SystemExit(main())
