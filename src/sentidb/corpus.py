"""语料抓取与入库的**唯一接缝**：`make_task_key` / `_fetch_raw` / `parse_raw` / `ingest_raw`。

## 为什么这些函数在这个模块

spec §7 把"抓取的输入从哪来"钉在 `request.task_key`（`<prefix>__<endpoint>_p<n>`，与
`state.db.tasks` 的 key 同形），把"取数器"钉在一个模块级函数 `_fetch_raw(task_key)`。
把它们放在 `cli.py` 里会让"task_key 怎么拼"与"命令怎么分派"粘在一起：`mm-request` 的
审批路径、`mm-corpus-add` / `mm-corpus-update` 都只是**调用方**，不该各自拥有抓取形状。

## 网络在哪一层，判据凭什么不联网

`_fetch_raw` 做三件事：校验 `task_key`、按端点族拼 URL（`FETCH_PATHS`）、把 URL 交给
`_http_get`。`_http_get` 是**唯一的网络出口**：默认实现 `_urllib_get` 真的发 HTTP；用例把
`_http_get` 换成 fake（返回一段字节并记下 URL），于是 URL 拼装与 `task_key` 校验仍然是
**生产代码**。这样"真实抓取路径"能在不联网的机器上被验证。

⚠️ **换 `_http_get` 会连 `_urllib_get` 一起绕过**（状态码判定、三个请求头、超时、压缩与
大小的处理都在那一层）——所以那一层不靠这个 fake 覆盖：`tests/test_corpus_cli.py` 另有一组
"注入假 `urlopen`、走真实 `_urllib_get`"的判据（`test_urllib_get_*`），D-59 ① 写的也是
这一分工（"哪一层由哪条判据覆盖"），不是含糊的"还是生产代码"。

## 抓回来的字节是什么形状

`parse_raw` 的契约是"**一条实体的平台响应** → 行投影"。**平台字段 → 列的映射只有一份**，
在 `sentidb.relational.loader`（`project_user` / `project_question` / `project_answer` /
`project_article` / `project_pin` + `PLATFORM_KINDS` + 单实体入口 `project_payload`，
spec `docs/superpowers/specs/2026-11-05-sentidb-single-entity-mapping.md`）：装载器的批量循环
与本模块调**同一批函数**，所以同一个实体经过两条路得到**逐列相同**的行（判据 M2）。
本模块因此**一个平台字段名都不写**。

**没有平台映射的 kind**（自定义 schema）仍按"键就是列名"直通，`src_id` 的比对/剔除语义不变
——那是本轮以前就有的能力；注册的五个 kind 则**一律**走映射（拿列形状的 payload 喂它会得到
一句"这看起来是一份行投影"，而不是被静默当成平台响应）。

## 分页端点族的响应是"明确拒绝"，不是"看起来能做"

`question_answers` / `answer_comments` / `followees` / `followers` **四个**端点族天然是分页的
（`{data, paging}` 一页多条），而映射只对**一条实体**的响应成立。所以 `parse_raw` 见到
**`data` 是数组且带 `paging`** 就报一句自己的错，消息里点名**这个 kind 实际走的端点族**
（`TASK_ENDPOINTS` 那一份；`answer` 说 `answers`，不是 `question_answers`）；`mm-corpus-add
question …` / `… comment …` 因此必然失败、语料零字节——判据
`tests/test_corpus_cli.py::test_the_paginated_endpoint_families_refuse_a_page_as_a_row_projection`
钉住这件事（谁把这一族改成能返回行投影，那条用例就会红）。
只有 `data` 数组、没有 `paging` 的响应**按行投影处理**（不能误杀自定义 schema 里一列真叫
`data` 的实体）——**「一页多条」不能入库**与**「这一族不能抓」是两件事**：分页族的字节由
`mm-crawl` 抓下来**按装载器的文件名落盘**（`<user_id>__followees_p0.json` /
`<answer_id>__answer_comments_p0.json`），入的是装载器那条批量的路，不是单实体的路。

## 真联网验收能证明什么

能证明两件事：**请求真的发出去了**（URL / cookie / 状态码），**且平台响应能被吃下**
（判据 M1/M2 用 `data/crawl/raw/` 的真实录制与 `tests/fixtures/zhihu/` 里的副本）。
**不能**证明的是：真实 cookie 下平台**今天**返回的形状与录制（2026-10）一致；
也不能证明 `articles/{id}` / `pins/{id}` 的**单实体**形状——那两条没有录制，
spec 的 §8.3 把这件事登记成"未验证"，不假装验证过。

**替代路径仍然只有跑脚本**（`scripts/make_mm_demo.py` / `scripts/migrate_line5_task14.py`
这两个 `load_all_multimodel` 的调用方）：`src/` 里没有、也不许有第二个装载入口。

## 向量投影写在哪

`ingest_raw` 走 `store.put(key, row=…, vector=…)`：**行与向量同一个提交点**（spec §4.3，
I-MODEL 的 `expected_projections` 对可向量化的 kind 要两份投影）。"哪一列是向量文本"
取 `sentidb.relational.loader.MM_VECTOR_TEXT`——那是装载器写进 `schema.json` 的
`vector_text` 的同一份口径，不在这里另立一套。**没有文本的实体按裁定①不欠向量**
（`relational.loader.load_all_multimodel` 的同一格），走 `put_row`。

## `task_key` 的形状

`<prefix>__<endpoint>_p<n>`：`prefix` 是抓取入口要的那个 id（用户 token / 问题 id /
回答 id），`endpoint` 是端点族，`p<n>` 是页号。形状是**外部契约**（与 `state.db.tasks`
对齐），所以下面有 `TASK_KEY_PATTERN` 一处定义，判据按它断形状而不是按某个具体的串。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from sentidb.relational.merge import merge_rows
from sentidb.identity import EntityKey

#: **只给判据用**的注入点：审批路径在 `ingest_raw` 返回之后、读 head 之前调它一次
#: （参数是**当前那个已打开的 store**——重新开一个会被库锁挡住，而且那也不是"同一个
#: 库上的另一个写者"）。默认 `None`（生产路径零成本）。用例在这里再提交一条别的实体，
#: 撑开"语料提交与读 head 之间插进别人的提交"那个窗口。
_after_request_ingest: Callable[[Any], None] | None = None

#: `task_key` 的形状（`<prefix>__<endpoint>_p<n>`）。**唯一一份**定义。
TASK_KEY_PATTERN = re.compile(r"^[^_].*__.+_p\d+$")

#: 「先读库里活行、再按列合并」对哪些 kind 生效。**只有 `user`**。
#:
#: 它的观测是**部分行**：列表投影给 `follower_count` / `answer_count` / `articles_count`，
#: 资料页给另外九列（`USER_PROFILE_COLUMNS`），两边都抓过的人只有合起来才是完整的一行。
#: 别的 kind 的投影就是**整条实体**（`project_answer` / `project_article` / `project_pin`
#: 一次说全）——给它们也叠旧行的后果是把"平台删了一列"伪装成"没变"，而那种缺失正是
#: `mm-profile` 的 `structured_missing` 要报出来的东西（计划 T-5 的 E3 就是这条）。
MERGE_KINDS = frozenset({"user"})

#: `kind` → 端点族。只定义"默认抓哪一族"，页号默认第一页。
TASK_ENDPOINTS: dict[str, str] = {
    "user": "members",
    "question": "question_answers",
    "answer": "answers",
    "article": "articles",
    "pin": "pins",
    "comment": "answer_comments",
}

#: 抓取的底座。与 `scripts/crawl_zhihu.py` 的 `BASE` 是同一个地址；`src/` 不许 import
#: `scripts/`，所以这里是 **`src/` 里的唯一一份**。
FETCH_BASE_URL = "https://www.zhihu.com/api/v4"

#: 关注 / 粉丝列表要的那一串 `include`（**照 `scripts/crawl_zhihu.py` 的
#: `RELATION_INCLUDE` 抄**，逐字同一份）。它决定列表项带哪些字段——装载器的
#: `USER_LISTING_COLUMNS`（`answer_count` / `articles_count` / `follower_count` …）吃的
#: 正是这几个；不给 `include` 时平台只回 id 与名字，那四列就永远是 `None`。
RELATION_INCLUDE = (
    "data[*].answer_count,articles_count,gender,follower_count,"
    "follower_count_text,is_followed,is_following,"
    "badge[?(type=best_answerer)].topics"
)

#: 端点族 → 路径模板。`{prefix}` 是 `task_key` 的第一段，`{offset}` 只给分页端点用。
#: 形状来自 `scripts/crawl_zhihu.py` 的 `SPEC` / `ROOT_SPEC`（那份爬虫是这套 URL 唯一的
#: 现成实现）。三档：**单实体**（`members` / `answers` / `articles` / `pins`，一次一条，
#: `parse_raw` 能吃）、**分页且用来枚举 id**（`question_answers`）、**分页且落盘给装载器**
#: （`answer_comments` / `followees` / `followers`）。
FETCH_PATHS: dict[str, str] = {
    "members": "members/{prefix}",
    "answers": "answers/{prefix}",
    "articles": "articles/{prefix}",
    "pins": "pins/{prefix}",
    # 没有"单条问题"这个端点（`questions/{qid}` 实测 403，见爬虫里 `ROOT_SPEC` 的注释）。
    "question_answers": "questions/{prefix}/answers?limit={limit}&offset={offset}",
    # 评论要用 `comment_v5` 那一版（旧的 `answers/{id}/comments` 不是它）。
    "answer_comments": ("comment_v5/answers/{prefix}/root_comment"
                        "?order_by=score&limit={limit}&offset={offset}"),
    # 关注网两族（一页 20 个**用户对象**，`{data, paging}`）。它们的消费者是
    # `mm-crawl --expand-follow`（拿 `data[].url_token` 当下一跳）与**装载器**
    # （`loader._follow_edges` 读 `*__followees_p*.json` = 出边、`*__followers_p*` = 入边）。
    #
    # ⚠️ 路径里的 `{prefix}` **必须是 `url_token`**：`members/{hex_id}/followees` 实测
    # **404**，而 `members/{hex_id}`（本体）是 **200** —— 子资源与本体行为不一致，同一个坑
    # 爬虫里也记着（`SPEC` 上方第 1 条硬约束）。所以扩散**先反查 token 再拼这一族**。
    "followees": ("members/{prefix}/followees?limit={limit}&offset={offset}"
                  "&include=" + RELATION_INCLUDE),
    "followers": ("members/{prefix}/followers?limit={limit}&offset={offset}"
                  "&include=" + RELATION_INCLUDE),
}

#: 分页端点的页大小（与爬虫的 `limit=20` 一致；`offset = PAGE_SIZE * (page - 1)`）。
PAGE_SIZE = 20

#: 单次抓取的超时（秒）。与爬虫一致：挂住的请求比失败的请求更难查。
FETCH_TIMEOUT_SECONDS = 30

#: **一条响应体的上限**（字节）。行投影是"一条实体"的形状，8 MiB 已经远大于任何一条；
#: 超过就是"端点给了一页/整库"或者对面在灌垃圾。有上限才谈得上"不把整个响应读进内存"。
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: cookie 从环境变量读：口令/凭据不进 `config` 表（那张表是**配额阈值**的家，会被导出/比对）。
FETCH_COOKIE_ENV = "SENTIDB_ZHIHU_COOKIE"
#: 爬虫（`scripts/crawl_zhihu.py`）一直用的名字。两处各读一套是实测出来的坑：
#: 用户把凭据写在 `data/.zhihu_cookie`、爬虫正常，而审批与 `mm-corpus-add` 永远
#: 403 —— 因为那些请求**根本没带凭据**。见 `read_cookie`。
FETCH_COOKIE_ENV_ALIAS = "ZHIHU_COOKIE"
#: 显式指定凭据文件（不给则看约定位置 `data/.zhihu_cookie`）。
FETCH_COOKIE_FILE_ENV = "SENTIDB_ZHIHU_COOKIE_FILE"

#: 抓取用的 User-Agent：与爬虫那套对齐（会话是浏览器建立的，UA 换了会被认出来）。
FETCH_USER_AGENT = ("Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Edg/153.0.0.0 Mobile Safari/537.36")


def make_task_key(kind: str, src_id: str | int, *, page: int = 1) -> str:
    """把一个实体 key 拼成抓取输入（`<prefix>__<endpoint>_p<n>`）。

    `prefix` 用**归一后的 `src_id`**（与 `member.src_id` 同一个写法）：拿原始 argv 拼
    会让 `answer 01001` 与 `answer 1001` 有两个 task_key，而抓取侧只认其中一个。
    端点族从 `TASK_ENDPOINTS` 查；未知 kind 原样当端点（自定义 schema 的 kind 不该
    因为这里没有表项就拼不出 key）。`page` 只接受正整数——`p0` 不是合法页号。

    **形状在这里当场校验，不留给调用方**：调用方（`mm-ws-add`）已经过 `EntityKey`
    归一，但本函数是 `request.task_key` 的**唯一构造点**，"调用方保证"不是机制
    ——`_x` / 空 kind / 含 `__` 的 id 都会拼出**正则匹配不上**或**有歧义**的串，而抓取
    侧只会得到一句"没有这个任务"。所以：`src_id` 非空、不含 `__`、无空白/控制字符；
    端点非空、≤ 64 字符、无 `__`；拼完必须过 `TASK_KEY_PATTERN`。
    """
    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        raise ValueError(f"task_key 的页号必须是正整数：收到 {page!r}")
    if isinstance(src_id, bool) or not isinstance(src_id, (str, int)):
        raise ValueError(f"task_key 的 src_id 必须是字符串或整数：收到 {src_id!r}")
    text_id = str(src_id)
    _check_token(text_id, what="task_key 的 src_id")
    if "__" in text_id:
        raise ValueError(
            f"task_key 的 src_id 不能含 '__'（它是 <prefix>__<endpoint>_p<n> 的分隔符）："
            f"收到 {text_id!r}")
    endpoint = TASK_ENDPOINTS.get(str(kind), str(kind))
    _check_token(endpoint, what="task_key 的 endpoint")
    if "__" in endpoint:
        raise ValueError(f"task_key 的 endpoint 不能含 '__'：收到 {endpoint!r}")
    if len(endpoint) > 64:
        raise ValueError(f"task_key 的 endpoint 太长：{len(endpoint)} 个字符（上限 64）")
    key = f"{text_id}__{endpoint}_p{page}"
    if TASK_KEY_PATTERN.fullmatch(key) is None:
        raise ValueError(
            f"拼出来的 task_key 不匹配抓取契约 {TASK_KEY_PATTERN.pattern!r}：{key!r}")
    return key


def _check_token(value: str, *, what: str) -> None:
    """抓取 key 的一段：非空、无空白/控制字符（`_x` 这种"看着像标识符"的首字符留给
    最终正则判——那里才有唯一的形状权威）。"""
    if not value:
        raise ValueError(f"{what} 不能为空")
    if any(ord(char) < 33 or ord(char) == 127 for char in value):
        raise ValueError(f"{what} 不能含空白或控制字符：收到 {value!r}")


def split_task_key(task_key: str) -> tuple[str, str, int]:
    """把 `task_key` 拆成 `(prefix, endpoint, page)`，形状不对当场 `ValueError`。

    拆解规则与 `make_task_key` **同一份形状**（`TASK_KEY_PATTERN`）：先按第一个 `__`
    分开 prefix，再从尾部 `rsplit("_p", 1)` 取页号——`prefix` 里允许出现 `_p`（用户
    token 可能长这样），所以不能从左往右切。
    """
    if not isinstance(task_key, str) or not task_key.strip():
        raise ValueError(f"task_key 必须是非空字符串：收到 {task_key!r}")
    if TASK_KEY_PATTERN.fullmatch(task_key) is None:
        raise ValueError(
            f"task_key 不匹配抓取契约 {TASK_KEY_PATTERN.pattern!r}：{task_key!r}"
            "（形状是 <prefix>__<endpoint>_p<n>，由 `make_task_key` 唯一构造）")
    prefix, rest = task_key.split("__", 1)
    endpoint, _separator, page_text = rest.rpartition("_p")
    if not endpoint or not page_text.isdigit():
        raise ValueError(f"task_key 的端点/页号拆不开：{task_key!r}")
    page = int(page_text)
    if page_text != str(page):
        # 生成侧（`make_task_key`）拼的是 `_p{int}`，没有前导零 ⇒ 解析侧也不收：
        # `_p007` 与 `_p7` 会被当成两个任务，而抓取侧只认其中一个。
        raise ValueError(
            f"task_key 的页号有前导零：{page_text!r}（{task_key!r}）——"
            "`make_task_key` 拼出来的页号没有前导零，`_p007` 与 `_p7` 不是同一个任务")
    if page < 1:
        # ⚠️ `_p0` 是**真的会出事**的：分页端点算出来的 `offset = 20*(0-1) = -20`。
        # 生成侧早就不收（`make_task_key` 要求 page ≥ 1），解析侧收下就是"唯一形状
        # 权威"不成立——同一个形状两个口径，早晚有人按错的那一侧写判据。
        raise ValueError(
            f"task_key 的页号必须 ≥ 1：{task_key!r}（`make_task_key` 只拼正整数页号；"
            "`_p0` 会让分页端点算出 offset=-20，`_p-1` 连形状都过不去）")
    return prefix, endpoint, page


def build_fetch_url(task_key: str) -> str:
    """`task_key` → 完整的抓取 URL（**只有这一处**拼抓取地址）。

    只认 `FETCH_PATHS` 里那些端点族：认不出来的端点当场 `ValueError`，而不是拼一个
    "看起来像 URL" 的串去撞 404——404 的文案里没有"这个端点族不存在"。
    """
    prefix, endpoint, page = split_task_key(task_key)
    template = FETCH_PATHS.get(endpoint)
    if template is None:
        raise ValueError(
            f"不认识的抓取端点族 {endpoint!r}（task_key={task_key!r}）："
            f"只认得 {' / '.join(sorted(FETCH_PATHS))}")
    path = template.format(prefix=urllib.parse.quote(prefix, safe=""),
                           limit=PAGE_SIZE, offset=PAGE_SIZE * (page - 1))
    return f"{FETCH_BASE_URL}/{path}"


def read_cookie() -> str | None:
    """凭据的唯一读取点：**三个来源，一个顺序**（与爬虫同一套规则）。

    ## 为什么要有这个函数

    在此之前凭据只从 `SENTIDB_ZHIHU_COOKIE` 读，而爬虫（`scripts/crawl_zhihu.py`）
    从 `ZHIHU_COOKIE` **或** `data/.zhihu_cookie` 读。后果是实测过的：用户明明把 cookie
    写在了 `data/.zhihu_cookie`、爬虫一直正常，而**审批与 `mm-corpus-add` 永远 403** ——
    因为它们发出的请求**根本没带 cookie**。403 看起来像"平台拒绝"，实际是"我们自己没带"。

    这种"同一个凭据两处各读一套"的病与本仓别的病同形（同一契约多份实现），所以规则
    收敛到**这一个函数**，爬虫那边另有一份是因为它先存在；两边的**顺序与名字**必须一致。

    ## 顺序（先环境变量、后文件；文件路径也可用环境变量指定）
    1. `SENTIDB_ZHIHU_COOKIE`（本模块一直用的名字）
    2. `ZHIHU_COOKIE`（爬虫用的名字，兼容既有的 shell 习惯）
    3. `SENTIDB_ZHIHU_COOKIE_FILE` 指向的文件
    4. 约定位置 `data/.zhihu_cookie`（相对**当前工作目录**——本项目的命令都从仓库根跑）

    ## 为什么要读文件而不是只读环境变量

    凭据是一段一千多字符的串，放进环境变量要每次 shell 都设、还容易进历史记录；
    `data/` 在 `.gitignore` 里，把 cookie 放那儿是**这个项目既有的约定**（爬虫就是这么用的）。
    读取失败**不抛**：没有凭据时照样发请求，让服务端的响应说真话（403 / 401 各有含义）。
    """
    for name in (FETCH_COOKIE_ENV, FETCH_COOKIE_ENV_ALIAS):
        value = os.environ.get(name)
        if value is not None and value.strip():
            return value.strip()
    path_env = os.environ.get(FETCH_COOKIE_FILE_ENV)
    candidates = []
    if path_env and path_env.strip():
        candidates.append(Path(path_env.strip()))
    candidates.append(Path("data") / ".zhihu_cookie")
    for path in candidates:
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text
        except OSError:
            continue
    return None


def _fetch_headers() -> dict[str, str]:
    """抓取请求头：UA + Referer 固定；凭据见 `read_cookie`。

    没有凭据时**照样发**（不是本地兜底一句"没配置"）：拿不到数据的真正原因应该由
    服务端的响应说出来（403 / 401 / 10003），而不是我们替它猜。默认实现把非 200 变成一句
    中文错误（见 `_urllib_get`）。

    `Accept-Encoding: identity` 是**拒绝压缩**：`urllib` 不解 gzip，拿回压缩字节只会让
    `parse_raw` 报"不是 UTF-8 JSON"——那个错指向的下一个动作是错的（去查数据格式，而真正
    的原因在传输协议）。服务端不理会这条、仍然压缩时由 `_urllib_get` 说清（见那里）。
    """
    headers = {"User-Agent": FETCH_USER_AGENT, "Referer": "https://www.zhihu.com/",
               "Accept-Encoding": "identity"}
    cookie = read_cookie()
    if cookie:
        headers["Cookie"] = cookie
    return headers


def _http_get(url: str) -> bytes:
    """**唯一的网络出口**：给一个完整 URL，返回响应体字节。

    这是判据的接缝：用例 `monkeypatch.setattr(sentidb.corpus, "_http_get", fake)`，
    fake 返回一段响应体并记下 URL。换的是**传输**，于是 `_fetch_raw` 里那些真正会出错的
    东西（task_key 校验、URL 拼装、端点族判定）仍然是生产代码。

    ⚠️ **换这一层会连 `_urllib_get` 一起绕过**（状态码判定、请求头、超时都在那一层）——
    所以 `_urllib_get` 自己另有一组"注入假 `urlopen`"的判据
    （`tests/test_corpus_cli.py` 里 `test_urllib_get_*`），不靠这一层的 fake 去覆盖它。
    """
    return _urllib_get(url)


def _urllib_get(url: str) -> bytes:
    """`_http_get` 的默认实现：真的发 HTTP。

    四条纪律，都为了让"错在哪"写在错误里：

    * **非 200 不读 body**：状态码先判，`read()` 一次都不调——403 的 body 是平台的一段
      HTML/JSON 噪声，读进来只会让它冒充"抓回来的数据坏了"；
    * **`HTTPError` / `URLError` / 其它 `OSError` 分开说**（403、连不上、socket 超时/管道断
      是三件不同的事；`URLError` 是 `OSError` 的子类，所以后者必须单独兜）；三者都是
      `RuntimeError`（`main()` 把它落 1）；
    * **没有 `.status` 的响应**单独一句「响应没有状态码」，不读成 "HTTP 0"；
    * **压缩响应直接拒绝**（请求头已经要了 `Accept-Encoding: identity`）：`urllib` 不解压，
      拿回 gzip 字节只会让 `parse_raw` 报"不是 UTF-8 JSON"——那个错指向的下一个动作是错的；
    * **响应有上限**（`MAX_RESPONSE_BYTES`）：`read(cap+1)` 判超限，而不是把一整页/整库读进
      内存；超限说"响应过大"，不冒充格式错误。
    """
    request = urllib.request.Request(url, headers=_fetch_headers())
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            raw_status = getattr(response, "status", None)
            if raw_status is None:
                # 这条**不是**"不可达"的兜底：`getattr(..., 0)` 会把它读成 HTTP 0，而那句
                # "HTTP 0" 对用户毫无意义。缺状态码的响应（自定义 opener / 非 http 的
                # `addinfourl` 老版本 / 中间层剥掉了 status）说清"没有状态码、本取数器只要
                # 200"，别让它冒充一个 HTTP 错误。
                raise RuntimeError(
                    f"抓取失败：响应没有状态码（{url}）——只有 http(s) 的 200 响应才是"
                    "「抓回来了」，没有状态码的响应不能被当成成功")
            status = int(raw_status)
            if status != 200:
                raise RuntimeError(f"抓取失败：HTTP {status}（{url}）")
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            if encoding and encoding != "identity":
                raise RuntimeError(
                    f"抓取失败：服务端返回了压缩响应（Content-Encoding: {encoding}），而这个"
                    f"取数器只要 identity（它不解压）：{url}——请去掉传输层的压缩，"
                    "否则拿回来的是压缩字节、下游会把它报成'不是 UTF-8 JSON'")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"抓取失败：HTTP {exc.code}（{url}）") from None
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"抓取失败：{exc}（{url}）") from None
    if len(body) > MAX_RESPONSE_BYTES:
        raise RuntimeError(
            f"抓取失败：响应过大（超过 {MAX_RESPONSE_BYTES} 字节上限）：{url}——"
            "一条实体的行投影不该有这么大，多半是端点给了一页/整库的响应")
    return body


def _fetch_raw(task_key: str) -> bytes:
    """抓取入口：给定 `task_key`，返回**原始字节**（解析归 `parse_raw`）。

    三件事按顺序：校验 key 的形状 → 按端点族拼 URL → 交给 `_http_get` 取字节。失败一律
    抛（`ValueError` 是形状/端点不对，`RuntimeError` 是网络/状态码），由调用方决定把
    它写成 `failed` 的 note 还是直接退出——**不返回空字节**：空字节会被 `parse_raw`
    报成"不是 JSON"，那个错看起来像抓取成功但内容坏了。

    用例的注入点在 `_http_get`，**不是本函数**（见模块 docstring）：替换本函数只能证明
    "调用点存在"，替换传输层才能证明"真实抓取代码跑通了"。
    """
    return _http_get(build_fetch_url(task_key))


def parse_raw(kind: str, src_id: str | int, raw: bytes, *,
              strict_fields: bool = False,
              ignored_out: list[str] | None = None) -> dict[str, Any]:
    """把 `_fetch_raw` 的原始字节解析成**行投影**的 values（不含 `src_id`）。

    ## 未登记的平台字段：默认忽略但点名，`strict_fields=True` 才拒绝

    平台响应 → 列的映射归 `loader.project_payload`（唯一一份）。它对**没登记**的字段的
    默认策略是"忽略但点名"：

    * 返回的那一行是 `loader.ProjectedRow`（`dict` 的子类），属性
      `ignored_fields` 是这次**没携带**的字段名（升序）；
    * `ignored_out` 给了就把同一份清单 extend 进去——那是给"不想依赖 `ProjectedRow`"
      的调用方的通道（`ingest_raw` / CLI 就是这么拿的）；
    * `strict_fields=True` ⇒ 恢复**拒绝**（`mm-corpus-*` 的 `--strict-fields` 打开它）。

    为什么默认忽略：知乎新加的 `exposed_medal` 在 4.9 万份录制里 0 命中，而"未知字段
    一律拒绝"的实测效果是平台每加一个字段、入库就全线挂掉。**静默**是不许的形态，
    所以点名必须跟着返回/输出走。

    ## 两条路，按 **kind** 分（不是按"payload 看起来像什么"分）

    * **有平台映射的 kind**（`relational.loader.PLATFORM_KINDS` 里登记的那五个）⇒ 交给
      `loader.project_payload`：错误对象 / 身份 / 类型 / 未登记字段四道闸 + 逐 kind 的映射。
      本模块**不写任何平台字段名**，于是"平台响应到列"的规则不会有两份；
    * **没有映射的 kind**（自定义 schema）⇒ 保留"键就是列名"的直通，值原样交给 `put_row`
      的列校验（多一个键会被当场拒，这正是我们要的：静默收下一个不存在的列，后果是
      "按那一列查不到"），并比对/剔除 `src_id`（既有语义，一个字节不动）。

    **为什么要按 kind 分**：按"看起来像不像平台响应"分是没有可判定定义的口径，而两条口径
    并存正是本轮要消灭的东西——上一轮审批测试全绿、真实数据全失败，就是因为夹具喂的是
    "键是列名"那种形状。

    ## 分页对象当场拒绝，而且说清是哪个 kind 的哪一族

    判据是"顶层 `data` 是**数组** **且**有 `paging`"（两个分页端点族的响应形状）。只认其中
    一个特征会把"某实体真有一列叫 `data` 且是数组"的合法行投影**误杀**（自定义 schema 的库
    会中招），而 `data` 是标量时又放行——三条口径不一致比没有闸更坏。所以：

    * `{"data": [...], "paging": …}` ⇒ 拒绝，消息里点名**这个 kind 实际走的端点族**
      （`TASK_ENDPOINTS` 那一份；`answer` 说 `answers`，不是 `question_answers`）；
    * `{"data": [...]}`（没有 `paging`）⇒ **按行投影处理**（它可能就是一条带 `data` 列的
      实体；真的不是时由库的列校验当场拒，那个错才对得上原因）；
    * `data` 是标量 ⇒ 同样按行投影处理。
    """
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError(f"raw 必须是 bytes：收到 {type(raw).__name__}")
    try:
        payload = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"抓取结果不是 UTF-8 JSON：{exc}") from None
    if not isinstance(payload, dict):
        raise ValueError(
            f"抓取结果必须是 JSON 对象（一条实体的列），收到 {type(payload).__name__}")
    if isinstance(payload.get("data"), list) and "paging" in payload:
        family = TASK_ENDPOINTS.get(str(kind))
        where = (f"`{kind}` 走的端点族 `{family}`" if family is not None
                 else f"`{kind}` 的端点族（自定义 schema：`TASK_ENDPOINTS` 里没有登记）")
        raise ValueError(
            f"抓取结果是**分页对象**（顶层 `data` 数组 + `paging`），不是一条实体的行投影："
            f"{where} 一次返回一页实体。平台单实体响应到行投影的映射**有 owner**"
            "（D-76：`relational.loader` 的 `project_*`），但它只对**一条实体**的响应成立；"
            f"一页多条不在它的契约里 ⇒ 这一族**不能**用 `mm-corpus-add` / `mm-corpus-update` "
            "入库（能给出单实体响应的端点族只有 `FETCH_PATHS` 里那几个：`members/` / "
            "`answers/` / `articles/` / `pins/`）。"
            "它们会以这个错误失败，而不是静默写进一条 id 与字段都拆错的实体")
    from sentidb.relational.loader import PLATFORM_KINDS, project_payload

    if str(kind) in PLATFORM_KINDS:
        # 平台形状：字段映射、四道闸、缺字段规则全在 `loader`（**唯一一份**）。
        return project_payload(str(kind), src_id, payload,
                               strict_fields=strict_fields, ignored_out=ignored_out)
    values = {str(name): value for name, value in payload.items()}
    if "src_id" in values:
        provided = str(values["src_id"])
        if provided != str(src_id):
            raise ValueError(
                f"抓取结果里的 src_id={provided!r} 与 key 的 {src_id!r} 不是同一个身份："
                "一条实体只能有一个身份（拒绝静默改 key）")
        values.pop("src_id")                      # 身份由 key 给；比对一致才丢
    return values


def _vector_text_column(kind: str) -> str:
    """这个 kind 的**向量文本列**：`MM_VECTOR_TEXT` 那一份（装载器写进 `schema.json` 的
    `vector_text` 与之同源），不在这里另立一套。

    库上记的那份与这一份对不上、而**这一次的实体没有文本**时当场拒绝（与装载器
    `load_all_multimodel` 的闸同一格）：那时"不写向量行"会让 `verify()` 把这条实体报成
    缺 `vector`——写侧按 A 判、校验侧按 B 放行，两句话都对不上还都不报错。
    """
    from sentidb.relational.loader import MM_VECTOR_TEXT

    column = MM_VECTOR_TEXT.get(kind)
    if column is None:
        raise ValueError(
            f"{kind} 不是可向量化的实体（`MM_VECTOR_TEXT` 里没有它）：它只有行投影，"
            "「哪一列是向量文本」对它没有答案")
    return column


def _vector_of(store, key: EntityKey, values: dict[str, Any],
               embedding) -> list[float] | None:
    """给一行算向量；**没有文本**的实体返回 `None`（裁定①：它不欠向量投影）。

    "有没有文本"按**装载器算向量用的那一列**判（`MM_VECTOR_TEXT`），与
    `load_all_multimodel` 是**同一句**：`row.get(col) or ""`——**假值即空、不做 strip**。
    这一句必须与装载器逐字同形：装载器那边 `or ""` 而这边 `str(value)` 的话，文本列是
    数字 `0` 时两边判定相反（一边"没有文本、不写向量"，一边"有文本、写一条 0 的向量"），
    两条口径各写各的，谁也发现不了。字符串化只发生在**送进模型之前**（`embed` 要 str）。
    """
    column = _vector_text_column(key.kind)
    text = values.get(column) or ""
    if not text:
        if store.vector_text.get(key.kind) != column:
            raise ValueError(
                f"这个库里 {key.kind} 的向量文本列**没有记下**（盘上记的是 "
                f"{store.vector_text.get(key.kind)!r}，这里用的是 {column!r}），而这条实体"
                f"（{key.kind}/{key.src_id}）**没有文本**。按裁定①它不写向量行，而这个库的"
                f"校验器不知道该放行它 ⇒ `verify()` 会把它报成缺 `vector`。"
                f"请用 `create_multimodel_store()` 重建这个库（它会把这份口径写进 "
                f"schema.json），或者先把实体的文本补上")
        return None
    if embedding is None:
        raise RuntimeError(
            f"{key.kind}/{key.src_id} 有向量投影，但这次没有给算向量的模型（embedding="
            f"None）：mm-corpus-* 与 mm-request --approve 的参数表里没有 --embedding，"
            f"模型必须由调用方按库记录的那个建好再传进来")
    return [float(component) for component in embedding.embed([str(text)])[0]]


def ingest_raw(store, kind: str, src_id: str | int, raw: bytes, *,
               embedding=None, strict_fields: bool = False,
               ignored_out: list[str] | None = None) -> int:
    """把一条抓取结果提交进语料库，返回**这次提交的 seq**（= 提交后立刻读到的 head）。

    `strict_fields` / `ignored_out` 原样转给 `parse_raw`：默认档**忽略未登记的平台
    字段但点名**，`ignored_out` 是点名清单的出口；`strict_fields=True` 恢复拒绝。

    **一次提交 = 一个实体及其全部投影**：可向量化、且有文本的实体走
    `store.put(key, row=…, vector=…)`，行与向量同一个提交点（spec §4.3）；没有文本的
    实体按裁定①走 `put_row`（它不欠向量）；`user` 不可向量化，也只有行投影。

    ## 单实体增量是**按列合并**，不是整行替换（D-97）

    `user` 的一次响应只说它**说得到**的列：列表投影给 `follower_count`，资料页的响应里
    根本没有这一列（投影成 `None`）。整行替换会让"先被列表页看见、后被抓了一次资料页"
    的那一列**消失**——真库的现场是 `depth=0` 的 32,566 个用户**全部**没有粉丝数，
    而只在列表里出现的 93,275 人全部有值（方向与"抓得越全越好"完全相反）。
    所以这里先读**库里的活行**，再交给 `merge_rows`（与装载器**同一个函数**）。

    只有 `user` 走这条（`MERGE_KINDS`）：其余 kind 的投影就是整条实体，叠旧行会把
    "平台删了一列"伪装成"没变"。

    `embedding` 是**算向量的模型**：`mm-request --approve` 与 `mm-corpus-*` 的参数表里都
    没有 `--embedding`（spec §6.1 的命令表），模型由调用方按 `schema.json` 记的那个建好
    传进来。可向量化、有文本、却没有模型 ⇒ `RuntimeError`（不是静默写半条实体）。

    返回 `store.head` 而不是行号——流程 C 要的是 `request.seq`（提交号），行号是行段里
    的位置，两者不是一回事。

    解析失败在**写之前**发生（`parse_raw` 先跑完），所以"抓取失败 ⇒ 语料零字节变动"
    这条判据不会被半条行破坏。
    """
    values = parse_raw(kind, src_id, raw, strict_fields=strict_fields,
                       ignored_out=ignored_out)
    key = EntityKey(str(kind), str(src_id))
    # **增量入库不是整行替换**（D-97）：这一份响应没说到的列，不许把库里已有的值
    # 抹成 None。同一次抓取的列表页与资料页携带的字段不同，整行替换会让
    # "先看到、后抓细"的那一列消失，而且不报错（实测：14329 → None）。
    #
    # 规则与顺序都在 `merge_rows`（**唯一实现**）：`None` 不覆盖已知值、`depth` 只许变小、
    # `detail_state` 只许升。这里只决定**哪些 kind 走它**（`MERGE_KINDS`，只有 `user`）。
    if key.kind in MERGE_KINDS:
        existing = store.get_row(key)      # 没有活行时返回 None（引擎的既有契约）
        if existing:
            values = merge_rows(existing, values)
    if not key.has_vector:
        store.put_row(key, values)
        return int(store.head)
    vector = _vector_of(store, key, values, embedding)
    if vector is None:
        store.put_row(key, values)                # 裁定①：没有文本 ⇒ 不欠向量
    else:
        store.put(key, row=values, vector=vector)
    return int(store.head)
