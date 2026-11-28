# 知乎真实录制夹具（`tests/fixtures/zhihu/`）

**这 6 个文件都是真实录制，不是合成 payload。**

来源：本机 `data/crawl/raw/`（71812 个响应；由 `scripts/crawl_zhihu.py` 抓取、逐字节落盘）。
`data/` 在 `.gitignore` 里 ⇒ 干净 `git archive` 副本里没有那份录制，所以把**用得着的那几条**
逐字节复制进仓库，让判据在副本里也跑得起来。

> 为什么非要"真的"：上一轮审批测试**全绿而真实数据全失败**，原因就是夹具形状与真实不符
> （用例喂的是"键是列名"的 payload，平台给的是 `content` / `author` / `created_time` 那一套）。
> 所以"这份夹具是真的"本身要被记录，并由用例钉住（`tests/test_row_projection.py` 里的
> provenance 用例：录制在时，这里每个文件与源录制**逐字节相同**）。

## 逐条出处

抓取时间与 HTTP 状态取自 `data/crawl/state.db` 的 `tasks` 表（`key` 即录制文件名去后缀）；
`n_bytes` 与仓库里这些文件的字节数逐条相同。

| 仓库里的文件 | 源录制（`data/crawl/raw/`） | 抓取时间 | HTTP | 字节 | 说明 |
|---|---|---|---:|---:|---|
| `user_000694b0d4a28fb13c524b5e1ce3d1a0.json` | `data/crawl/raw/000694b0d4a28fb13c524b5e1ce3d1a0__profile_p0.json` | 2026-10-10T21:02:10 | 200 | 914 | `type=people` 的资料响应（`members/{hex_id}`）；`url_token=83-78-75-92` |
| `answer_1000002183.json` | `data/crawl/raw/1000002183__answer_detail_p0.json` | 2026-10-10T17:21:44 | 200 | 1821 | `type=answer` 的单实体响应（`answers/{id}`，带 `podcast_audio_enter` 等渲染字段）；`author.id` 是 32 位 hex |
| `answers_page_e797111a.json` | `data/crawl/raw/e797111a63f412f877312a1be449c0da__answers_p0.json` | 2026-10-02T07:42:33 | 200 | 2220 | **列表版**形状（`{data, paging}`，一页 1 条）：比详情版多 `excerpt` / `reaction` —— 规则 1（取更完整的正文）与统计量的现场 |
| `error_1956868547574734960.json` | `data/crawl/raw/1956868547574734960__answer_detail_p0.json` | 2026-10-10T17:47:21 | 404 | 108 | `{"error": {"code": 4041, "name": "ResourceNotFoundException", …}}`——真实录制里**失败响应也落盘**（detail 族 11 条、profile 族 614 条） |
| `article_2082414616102098911.json` | `data/crawl/raw/d860be5f2341068337e4fd21cd74aae3__articles_p0.json` 的 `data[0]` | 2026-10-03T10:23:42 | 200 | 1210 | **从真实分页响应里摘出的实体对象**（`type=article`）。⚠️ `articles/{id}` 的**单实体响应没有录制**（爬虫只抓列表页）⇒ 形状按列表项写、**未验证**（spec §8.3） |
| `pin_1377028186048524288.json` | `data/crawl/raw/855c2e5da452cdf7f79b5dc5e97150ee__pins_p0.json` 的 `data[0]` | 2026-10-03T11:18:09 | 200 | 1243 | 同上（`type=pin`，`content` 是结构化块数组）。单实体形状同样**未验证** |

## 两个摘出来的文件的摘取方式

`article_…json` / `pin_…json` 不是手写的：读源分页响应、取 `data[0]`、用
`json.dumps(…, ensure_ascii=False)` 重新序列化一次（保留原始字符串内容）。
provenance 用例重复这个摘取，并要求**逐字节相同**——所以换源文件或改摘取方式会红。

## 它们各自钉什么

| 文件 | 判据 |
|---|---|
| user | M1（`mm-corpus-add user` rc=0）、M2（与 `load_all_multimodel` 逐列相等） |
| answer | M1、M2、M5（`body_text` 走纯文本、`author_id` 是 hex） |
| answers_page | 规则 1（列表版更长时胜出）与 `reaction.statistics` 的统计量 |
| error | 错误对象闸（M1'）：消息要带 `code`/`name`/`message`，不许报成"不是 UTF-8 JSON" |
| article / pin | M2（**UNVERIFIED 形状**，见 spec §8.3） |
