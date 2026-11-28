"""把 `data/crawl/raw/` 的原始响应装进七张表。

**这模块的作用不是"做个 ETL"，而是拿真实数据去撞模式**：真把 3,690 个用户、1,439 条回答、
4,115 条边灌进去，才会暴露哪个字段列表端点不给（`voteup_count` 实测 100% 缺失）、哪条外键
会悬空（关注边指向"只在列表里出现过"、**没有** `users` 行的用户）、哪个 `NOT NULL` 会被打破。

## 三条实测得到的提取规则（数字都是量出来的，别随手改）

1. **正文取详情版**：两版纯文本 **99.0% 相同**，那 **1.0%（14 条）确实是列表版截断**（全部是
   全文更长，中位差 8 字）。只读详情版与只读列表版行数**一模一样**，区别只在 14 条正文被悄悄
   截断 ⇒ `pick_body()` 真的在比较，不是"我们只读了哪个文件"。
2. **HTML 按块级换行**：朴素剥标签会把相邻段落粘连——`…台式不会？` 与 `真实的情况是这样的：`
   直接接上，**改变语义**。块级标签转换行、行内标签直删、`img`/`noscript` 删除。
3. **空白必须归一化**：实测有 2 条"差异"纯粹是列表版 URL 前的缩进空格。

外键补行也是硬约束：关注边会指向"只在列表里出现过、没有 `users` 行"的用户 ⇒ **必须先为边的
端点补行**，否则外键直接炸（补完之后实测**悬空边为 0**）。这一条现在是**数据库守着的**：
`store.py` 打开连接就 `PRAGMA foreign_keys = ON`，`foreign_key_violations()` 随查随有。

## 两条写入路径（`load_all()` 按 `store` 的类型分派）

| 入口 | SQLite（`RelationalStore`） | 多模型（`MultiModelStore`） |
|---|---|---|
| | `_load_all_relational` | `load_all_multimodel` |
| 写入 | 12 处 `INSERT OR IGNORE/REPLACE` + 建表 | 每条实体**一次 `put()`**、每条边一次 `put_edge()` |

真正的价值在**提取**那一半（`html_to_text` / `pin_to_text` / `pick_body`）——拿真数据实测
出来的（G4/G5/G6），两条路径**共用、一行没改**；两边给出同一批值这件事由
`tests/test_oracle.py` 拿 `data/relational.db` 逐行对拍钉着（`contents` 在多模型库里是派生的：
它在 SQL 路径里本来就从另外三张表算出来）。
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from sentidb.identity import EntityKey
from sentidb.multimodel import INDEX_ORDER, EdgeOp, MultiModelStore, PutOp, RowOp
from sentidb.relational.store import RelationalStore
from sentidb.relational import schema
#: 来源强弱的**顺序**与两条合并规则都在 `merge.py`（`DEPTH_*` 从这里 import，不再自己写一遍）。
from sentidb.relational.merge import DEPTH_BODY, DEPTH_FULL, DEPTH_LIST, merge_rows

# 块级标签 → 换行。行内标签直接删。这不是"美观"，是**正确性**：
# 朴素剥标签会让 `<p>甲</p><p>乙</p>` 变成 `甲乙`，把两段粘成一句。
_BLOCK = re.compile(r"</p>|</li>|</h[1-6]>|</figure>|</figcaption>|</div>|"
                    r"<br\s*/?>|<hr\s*/?>|</tr>|</td>")
_DROP = re.compile(r"<(script|style|noscript|img)\b[^>]*>.*?</\1>|<img\b[^>]*/?>", re.S | re.I)


def html_to_text(html: str | None) -> str:
    """HTML → 纯文本：块级转换行、行内直删、最后归一化空白（规则 2 与 3）。"""
    if not html:
        return ""
    text = _DROP.sub(" ", html)
    text = _BLOCK.sub("\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">"))
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def pin_to_text(content) -> str:
    """想法的 `content` 是**结构化块数组**，不是字符串。

    实测一条想法可能有 1~15 个块。要拼 `own_text`（纯文本）而不是 `content`（带 `[捂脸]`
    这类表情标记）——用后者会把标记喂进向量模型。
    """
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict):
            parts.append(block.get("own_text") or block.get("content") or "")
    return "\n".join(part for part in parts if part).strip()


def pick_body(list_text: str | None, detail_text: str | None) -> tuple[str, bool]:
    """规则 1：取更完整的那一版，返回 `(正文, 列表版是否更长)`。

    空白先归一化再比（规则 3），否则列表版 URL 前的缩进空格会让**内容相同**的正文判成
    "不同"。长度打平时取详情版——它是权威版，列表版只是它的投影。
    """
    detail = detail_text or ""
    listing = list_text or ""
    if len(listing) > len(detail):
        return listing, True
    return detail, False


def read_json(path: Path):
    """读一个 JSON 响应；读不了（坏文件/半截写）就当没有，不让一个坏文件掀掉整次载入。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def foreign_key_violations(store: RelationalStore) -> list[tuple]:
    """`PRAGMA foreign_key_check` 的结果——悬空外键的**权威读数**，空列表即零悬空。

    为什么不用"自己写 JOIN 去找"：那等于把外键的定义抄第二遍，两份真值迟早不一致。这条
    PRAGMA 查的正是建表时写下的那 7 条。
    """
    return [tuple(row) for row in store.execute("PRAGMA foreign_key_check")]


# ---------------------------------------------------------------- 各阶段的取数


def _glob(raw_dir: Path, suffix: str, ) -> list[Path]:
    """按文件名后缀取文件，并**排序**：载入结果不该随文件系统的返回顺序变。"""
    return sorted(raw_dir.glob(f"*__{suffix}.json"))


def _listed_users(raw_dir: Path) -> dict[str, dict]:
    """所有出现在关注列表里的用户（`followees`/`followers` 各两页），按 id 去重。"""
    seen: dict[str, dict] = {}
    for suffix in ("followees_p0", "followers_p0", "followees_p1", "followers_p1"):
        for path in _glob(raw_dir, suffix):
            for user in (read_json(path) or {}).get("data") or []:
                if isinstance(user, dict) and user.get("id"):
                    seen.setdefault(user["id"], user)
    return seen


def _insert_placeholder_user(store: RelationalStore, user_id: str, url_token=None,
                             name=None, depth: int = DEPTH_BODY) -> None:
    """为只有 id 的用户补一行。

    **这不是可选的**：`follows` 的两列、`answers`/`articles`/`pins` 的 `author_id` 都有外键
    指向 `users`，而真实数据里这些端点常常只有 id（知乎的列表投影、回答里嵌套的 `author`）。
    不补行，`INSERT` 会直接 `IntegrityError`（G2）。
    """
    store.execute(
        """INSERT OR IGNORE INTO users
           (user_id,url_token,name,headline,gender,is_org,is_vip,
            follower_count,answer_count,articles_count,voteup_count,
            thanked_count,detail_state,depth,found_via)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'list',?,NULL)""",
        (user_id, url_token, name, None, None, 0, 0, None, None, None, None, None, depth))


def _load_users(store: RelationalStore, raw_dir: Path) -> None:
    """第 1、2 步：先铺列表投影，再用完整资料覆盖（`ON CONFLICT DO UPDATE`）。"""
    rows = []
    for user_id, user in _listed_users(raw_dir).items():
        vip = user.get("vip_info") or {}
        rows.append((user_id, user.get("url_token"), user.get("name"), user.get("headline"),
                     user.get("gender"), bool(user.get("is_org")), bool(vip.get("is_vip")),
                     user.get("follower_count"), user.get("answer_count"),
                     user.get("articles_count"), None, None, "list", DEPTH_LIST, None))
    store.executemany(
        """INSERT OR IGNORE INTO users
           (user_id,url_token,name,headline,gender,is_org,is_vip,
            follower_count,answer_count,articles_count,voteup_count,
            thanked_count,detail_state,depth,found_via)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)

    for path in _glob(raw_dir, "profile_p0"):
        profile = read_json(path)
        if not isinstance(profile, dict) or not profile.get("id"):
            continue
        vip = profile.get("vip_info") or {}
        # 完整资料里的计数是权威的，所以整行覆盖；`found_via` 保持原值（它是"谁把这个人
        # 带进来的"，不是资料的一部分）。
        store.execute(
            """INSERT INTO users
               (user_id,url_token,name,headline,gender,is_org,is_vip,follower_count,
                answer_count,articles_count,voteup_count,thanked_count,
                detail_state,depth,found_via)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'full',?,NULL)
               ON CONFLICT(user_id) DO UPDATE SET
                 url_token=excluded.url_token, name=excluded.name,
                 headline=excluded.headline, gender=excluded.gender,
                 is_org=excluded.is_org, is_vip=excluded.is_vip,
                 follower_count=excluded.follower_count,
                 detail_state='full', depth=?""",
            (profile["id"], profile.get("url_token"), profile.get("name"),
             profile.get("headline"), profile.get("gender"), bool(profile.get("is_org")),
             bool(vip.get("is_vip")), profile.get("follower_count"), None, None, None, None,
             DEPTH_FULL, DEPTH_FULL))


def _list_bodies(raw_dir: Path) -> dict[str, str]:
    """列表版回答的纯文本，按 answer_id 索引——规则 1 的对照物。"""
    bodies: dict[str, str] = {}
    for path in _glob(raw_dir, "answers_p0"):
        for answer in (read_json(path) or {}).get("data") or []:
            if isinstance(answer, dict) and answer.get("id"):
                bodies.setdefault(str(answer["id"]), html_to_text(answer.get("content")))
    return bodies


def _load_answers(store: RelationalStore, raw_dir: Path) -> int:
    """第 3 步：问题 + 回答，正文取**详情版与列表版里更完整的那个**（规则 1）。"""
    listing = _list_bodies(raw_dir)
    list_wins = 0
    for path in _glob(raw_dir, "answer_detail_p0"):
        answer = read_json(path)
        if not isinstance(answer, dict) or not answer.get("id"):
            continue
        question = answer.get("question") or {}
        if question.get("id"):
            store.execute("INSERT OR IGNORE INTO questions VALUES(?,?,?,?)",
                          (int(question["id"]), question.get("title") or "",
                           question.get("created"), question.get("updated_time")))
        author = answer.get("author") or {}
        author_id = author.get("id")
        if not author_id:
            continue          # `author_id NOT NULL` + 外键：没有作者的行走不下去
        _insert_placeholder_user(store, author_id, author.get("url_token"),
                                 author.get("name"))
        body_html = answer.get("content")
        body_text, from_list = pick_body(listing.get(str(answer["id"])),
                                         html_to_text(body_html))
        list_wins += int(from_list)
        stats = (answer.get("reaction") or {}).get("statistics") or {}
        store.execute("INSERT OR REPLACE INTO answers VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (int(answer["id"]),
                       int(question["id"]) if question.get("id") else None, author_id,
                       body_text, body_html, answer.get("excerpt"),
                       answer.get("created_time") or 0, answer.get("updated_time") or 0,
                       answer.get("voteup_count"), stats.get("like_count"),
                       stats.get("favorites"), answer.get("comment_count") or 0,
                       1 if answer.get("is_collapsed") else 0))
    return list_wins


def _load_articles(store: RelationalStore, raw_dir: Path) -> None:
    """第 4 步：文章。只有 `excerpt`，**没有正文**（设计文档 §1）。"""
    for path in _glob(raw_dir, "articles_p0"):
        owner = path.name.split("__")[0]
        for article in (read_json(path) or {}).get("data") or []:
            author = article.get("author") or {}
            author_id = author.get("id") or owner
            _insert_placeholder_user(store, author_id, author.get("url_token"),
                                     author.get("name"))
            stats = (article.get("reaction") or {}).get("statistics") or {}
            store.execute("INSERT OR REPLACE INTO articles VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (int(article["id"]), author_id, article.get("title"),
                           article.get("excerpt"), article.get("created") or 0,
                           article.get("updated") or 0, None, stats.get("like_count"),
                           stats.get("favorites"), article.get("comment_count"),
                           1 if article.get("paid_info") else 0))


def _load_pins(store: RelationalStore, raw_dir: Path) -> None:
    """第 5 步：想法（正文是结构化块数组，见 `pin_to_text`）。"""
    for path in _glob(raw_dir, "pins_p0"):
        owner = path.name.split("__")[0]
        for pin in (read_json(path) or {}).get("data") or []:
            author = pin.get("author") or {}
            author_id = author.get("id") or owner
            _insert_placeholder_user(store, author_id, author.get("url_token"),
                                     author.get("name"))
            store.execute("INSERT OR REPLACE INTO pins VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (int(pin["id"]), author_id, pin_to_text(pin.get("content")),
                           pin.get("created") or 0, pin.get("updated") or 0,
                           pin.get("like_count"), pin.get("comment_count"),
                           pin.get("reaction_count"), pin.get("repin_count"),
                           pin.get("source_pin_id") or None, pin.get("state"),
                           1 if pin.get("is_deleted") else 0))


def _follow_edges(raw_dir: Path) -> set[tuple[str, str]]:
    """两个方向都抓了，所以两边都记：`followees` 是出边，`followers` 是入边。

    去重是必须的：同一条边可能出现在 A 的出边里、也可能出现在 B 的入边里，而 `follows` 的
    主键是 `(follower_id, followee_id)`。
    """
    edges: set[tuple[str, str]] = set()
    for suffix, reversed_ in (("followees_p0", False), ("followees_p1", False),
                              ("followers_p0", True), ("followers_p1", True)):
        for path in _glob(raw_dir, suffix):
            source = path.name.split("__")[0]
            for user in (read_json(path) or {}).get("data") or []:
                if isinstance(user, dict) and user.get("id"):
                    edges.add((user["id"], source) if reversed_ else (source, user["id"]))
    return edges


def _load_follows(store: RelationalStore, raw_dir: Path) -> None:
    """第 6 步：关注边。端点先补行，再插边——顺序反了就会 `IntegrityError`。"""
    edges = _follow_edges(raw_dir)
    for follower, followee in sorted(edges):
        _insert_placeholder_user(store, follower)
        _insert_placeholder_user(store, followee)
    store.executemany("INSERT OR IGNORE INTO follows VALUES(?,?)", sorted(edges))


def _load_comments(store: RelationalStore, raw_dir: Path) -> None:
    """第 6 步：**评论**。数据来自爬虫的 `answer_comments` 任务，逐条落盘成
    `<answer_id>__answer_comments_p<页>.json` ⇒ 回答 id 从**文件名**取（与 `articles`/`pins`
    那里 `path.name.split("__")[0]` 是同一招）。

    ⚠️ **`INSERT OR REPLACE`**：同一条评论可能被重复抓到（重跑、翻页重叠），以 `comment_id`
    为准覆盖 ⇒ 幂等。⚠️ **作者要补行**：`comments.author_id` 有外键指向 `users`，而评论作者
    大多是从评论里新发现的 ⇒ 不补就 `IntegrityError`。
    """
    for path in sorted(raw_dir.glob("*__answer_comments_p*.json")):
        answer_id = path.name.split("__")[0]
        if not answer_id.isdigit():
            continue                      # `answer_id NOT NULL`：不是 id 的文件名走不下去
        payload = read_json(path)
        if not isinstance(payload, dict):
            continue
        for c in payload.get("data") or []:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            author = c.get("author") or {}
            author_id = author.get("id")
            if not author_id:
                continue                  # `author_id NOT NULL`：没有作者的评论走不下去
            _insert_placeholder_user(store, author_id, author.get("url_token"),
                                     author.get("name"))
            store.execute(
                "INSERT OR REPLACE INTO comments VALUES(?,?,?,?,?,?,?,?,?)",
                (int(c["id"]), int(answer_id), author_id,
                 html_to_text(c.get("content")) or "",
                 c.get("like_count"), c.get("dislike_count"),
                 c.get("created_time") or 0,
                 c.get("child_comment_count") or 0,
                 1 if c.get("is_author") else 0))


def _load_contents(store: RelationalStore) -> None:
    """第 7 步：多态正文表（`answer` / `article` / `pin`）。`articles` 的正文列是 `excerpt`
    （它**没有**正文，设计文档 §1），其余是 `body_text`。
    """
    for owner_type, table, id_column in (("answer", "answers", "answer_id"),
                                         ("article", "articles", "article_id"),
                                         ("pin", "pins", "pin_id")):
        body_column = "excerpt" if table == "articles" else "body_text"
        rows = store.execute(
            f"SELECT {id_column}, {body_column} FROM {table} "
            f"WHERE {body_column} IS NOT NULL AND {body_column} <> ''").fetchall()
        store.executemany("INSERT OR IGNORE INTO contents VALUES(?,?,?,?)",
                          [(row[0], owner_type, row[0], row[1]) for row in rows])


# ============================================================================
# 写入的另一半：`MultiModelStore`（一个实体一次 `put()`）
# ============================================================================
#
# 提取那三条规则与取数函数（`_glob` / `_listed_users` / `_list_bodies` / `_follow_edges`）两边
# 共用、一行没改；换掉的只有"把值落到介质上"这一段，而两边的**提交语义不同**：SQL 路径边提取
# 边插、整个载入一个事务；多模型路径先**在内存里把每个实体的最终行合并出来**，再每条实体一次
# `put()`（`put` 自己就是一次提交，spec §4.3）。后者的合并不是优化，是**判据 4 的现场**：
# `put` 的调用次数必须等于实体数。

#: 多模型库的模式：**与 `data/relational.db` 的七张表逐列对应**（主键统一叫 `src_id`）。**刻意
#: 不用 `multimodel.DEFAULT_SCHEMA`**：那五张是示例小表（`user` 只有五列），列少了"迁移后与
#: oracle 逐行相同"这条判据就没得比（G6：行数一个不差，正文被静默截断）。`contents` **不在这里**
#: ——它没有实体身份，在 SQL 路径里本来就从另外三张表算出来（`_load_contents` 是一个 SELECT）。
MM_SCHEMA: dict[str, tuple[str, ...]] = {
    "user": ("src_id", "url_token", "name", "headline", "gender", "is_org", "is_vip",
             "follower_count", "answer_count", "articles_count", "voteup_count",
             "thanked_count", "detail_state", "depth", "found_via"),
    "question": ("src_id", "title", "created_at", "updated_at"),
    "answer": ("src_id", "author_id", "question_id", "body_text", "body_html", "excerpt",
               "created_at", "updated_at", "voteup_count", "like_count", "favorite_count",
               "comment_count", "is_collapsed"),
    "article": ("src_id", "author_id", "title", "excerpt", "created_at", "updated_at",
                "voteup_count", "like_count", "favorite_count", "comment_count", "is_paid"),
    "pin": ("src_id", "author_id", "body_text", "created_at", "updated_at", "like_count",
            "comment_count", "reaction_count", "repin_count", "source_pin_id", "state",
            "is_deleted"),
    # 评论。列与关系库那张 `comments` 表**逐一对应**（不对应的话迁移的判据 3 会红）。`answer_id`
    # **在关系库里刻意没有外键**（理由见 schema.py 与设计文档 §3）：评论按回答 id 独立抓来，
    # 那条回答可能没被装载 ⇒ 这里也不需要"先有回答"。
    "comment": ("src_id", "answer_id", "author_id", "body_text", "like_count",
                "dislike_count", "created_at", "child_comment_count", "is_author"),
}

#: 二级索引：与 `data/relational.db` 上的那 8 条一一对应（`idx_answers_voteup` 等）。长文本列
#: （正文）刻意不在里面——它撑爆结点页（见 `multimodel` 模块文档）。
MM_INDEXES: dict[str, tuple[str, ...]] = {
    "user": ("follower_count", "answer_count"),
    "question": ("created_at",),
    "answer": ("author_id", "question_id", "voteup_count", "created_at"),
    "article": ("author_id", "like_count"),
    "pin": ("author_id", "like_count"),
    # 评论的两条，对着两条真实查询：某条回答下的评论 / 某人评论过哪些回答。正文（`body_text`）
    # 刻意不建 —— 它撑爆结点页（本模块同一条口径）。
    "comment": ("answer_id", "author_id"),
}

#: 哪些表在**多模型库**里有对应的实体 kind（表名 → kind）。
#:
#: ⚠️ 这是**与 `schema.TABLES` 平行的第二份清单**：漏改一处，迁移的**判据 1** 就会在那张表上
#: `KeyError`（`comments` 就漏过一次——装进去了却没被数出来）。现在有一条用例钉着"两份清单
#: 同集合"（`tests/test_relational_loader.py`）。`follows` / `contents` **不在**里面（派生的）。
MM_ROW_TABLES: dict[str, str] = {"users": "user", "questions": "question",
                                "answers": "answer", "articles": "article",
                                "pins": "pin", "comments": "comment"}
#: 多态正文表的三来源：表名 → (owner_type, 正文列)。
MM_BODY_SOURCES: tuple[tuple[str, str, str], ...] = (
    ("answers", "answer", "body_text"),
    ("articles", "article", "excerpt"),
    ("pins", "pin", "body_text"))


#: 「是否归一化」的探针文本：**固定一条**、不含任何用户数据。为什么要实测而不是读声明：本仓
#: 两个 embedding 实现把 `normalize_embeddings=True` 写死在 `_encode()` / 除法里，**实例上没有
#: 这个属性**；而这一格决定「两份库的分数能不能直接比」（归一化与否差一个常数因子）。
NORMALIZE_PROBE_TEXT = "sentidb: embedding identity probe"
#: 探针判据的容差。float32 累加的误差在 1e-7 量级；而一个**没归一化**的模型离 1
#: 远得多（实测 `[0.1] * 8` 的范式 0.283），所以 1e-3 既不会误判也不会漏判。
NORMALIZE_TOLERANCE = 1e-3


def _declared_normalize(embedding):
    """实例/类上**声明过**的归一化旗标；没声明返回 `None`（**不猜**）。"""
    for attribute in ("normalize_embeddings", "normalize"):
        value = getattr(embedding, attribute, None)
        if isinstance(value, bool):
            return value
    return None


def _measured_normalize(embedding):
    """编一条探针文本，量 L2 范数是不是 1；量不出来返回 `None`（未记录）。"""
    try:
        matrix = embedding.embed([NORMALIZE_PROBE_TEXT])
        row = matrix[0]
        square = 0.0
        for component in row:
            component = float(component)
            square += component * component
    except Exception:                       # noqa: BLE001 —— 探针失败不该弄死建库
        # 一个编不出向量的模型在随后装载时会自己炸（那里有正经的中文报错）；
        # 身份记录这一层只负责「量不到就写未记录」，不替装载路径做失败判定。
        return None
    return abs(square ** 0.5 - 1.0) <= NORMALIZE_TOLERANCE


def embedding_identity(embedding) -> dict | None:
    """把一个作图模型实例翻成 `schema.json` 的 `embedding` **六键**（D-94 / 06 §4.3）。

    `None` = 调用方没给模型——盘上**一个字都不写**（与老库同形：`embedding_recorded is None`）。
    六格各自的**真值来源**写在这里，免得下一个人以为它们都是"读属性"：

    | 键 | 来源 | 读不到时 |
    |---|---|---|
    | `name` | `type(embedding).__name__`（与开库闸门比对的那个数） | ——（总有） |
    | `model` | `embedding.model_name`（`BgeEmbedding` 的构造参数） | `None` |
    | `dim` | `embedding.dim`（`EmbeddingModel` 协议里就有） | `None` |
    | `normalize` | 先读声明，没有就**实测一条探针**的 L2 范数 | `None` |
    | `query_instruction` | `embedding.query_instruction` | `None` |
    | `query_side` | **代码路径**：有 `embed_query` ⇒ `query`，否则 `document` |

    `query_side` 是**声明**不是实测（对称模型的 `embed_query` 就是 `embed`，照实写 `query`）。
    **形状**：恒为六个键（缺的写 `None`）——多一个不认识的键会被 `create()` 当场拒。
    """
    if embedding is None:
        return None
    dim = getattr(embedding, "dim", None)
    if isinstance(dim, bool) or not isinstance(dim, int):
        dim = None                          # 不是整数就记未记录，不去 `int()` 一个字符串
    model = getattr(embedding, "model_name", None)
    instruction = getattr(embedding, "query_instruction", None)
    normalize = _declared_normalize(embedding)
    if normalize is None:
        normalize = _measured_normalize(embedding)
    return {"name": type(embedding).__name__,
            "model": model if isinstance(model, str) else None,
            "dim": dim,
            "normalize": normalize,
            "query_instruction": instruction if isinstance(instruction, str) else None,
            "query_side": "query" if callable(getattr(embedding, "embed_query", None))
                          else "document"}


def create_multimodel_store(path, *, order: int = INDEX_ORDER, embedding=None):
    """建一个**装着这套模式**的多模型库并返回它（表集合见 `MM_SCHEMA` 与 `schema.TABLES`）。

    `order` 的默认值就是 `MultiModelStore` 的 `INDEX_ORDER`（T-l2 之后是 **255**）。
    ⚠️ 它**不再是"键长上限"的来源**：一页按字节装满（D-41），键长由业务契约
    `MAX_INDEX_KEY`（115 B）卡，两者已解耦——拿 `max_key_bytes(order)` 反推键长只会得到
    3 B，按它卡会把真实库 83.2% 的索引条目当场拒掉。

    ## 为什么"记下建库的模型"必须落在这里

    `MultiModelStore.__init__` 那条"同维度、不同模型"的校验**只有盘上记过时才可能触发**，而
    **建这个库的唯一入口就是这里**（`load_all_multimodel` 只往已建好的库里灌数据）。`create()`
    之后 schema.json 已经冻结 ⇒ 再没有第二个合法写入时机。不记的后果：盘上永远没有
    `embedding` 这一段 ⇒ 那道校验在生产上**一次都跑不到**，而手工 `create(embedding_name=…)`
    的用例照样全绿（判据见 `tests/test_mm_facade.py` 的
    `test_a_store_built_by_the_loader_records_the_model`）。

    **只在调用方给了 `embedding` 时才记**：不给 = "建库时没说是谁"，盘上**一个字都不写**
    （与老库同形）。不能反过来"猜一个默认记上"——那会让"老库"与"新库"在盘上再也分不开，也
    把 `spec §4.7` 的"没记录就一个字都不写"推翻；生产调用方
    （`scripts/migrate_line5_task14.py`）**必须**把自己要用的模型在这里声明出来。记的是
    **类名**而不是实例：开库的人手上只有一个实例，能拿去与盘上对上的只有"这是哪个类"。

    同一个时机还写两样东西（写侧按一份口径跳过一条实体，校验侧只能从盘上读）：
    `vector_text=MM_VECTOR_TEXT` 记下"每个 kind 哪一列是向量文本来源"；以及
    `embedding_identity(embedding)` 的六格（类名不是模型身份：`model_name` /
    `query_instruction` 都是构造器参数，改了两者盘上一个字节都不变）。量法只有那一处。
    """
    store = MultiModelStore(path, order=order, embedding=embedding)
    store.create(MM_SCHEMA, MM_INDEXES,
                 embedding_name=None if embedding is None else type(embedding).__name__,
                 embedding_identity=embedding_identity(embedding),
                 vector_text=MM_VECTOR_TEXT)
    return store


# ============================================================================
# 平台响应 → 行投影（**唯一一份**；spec 2026-11-05-sentidb-single-entity-mapping.md）
# ============================================================================
#
# 映射的真值就是本模块：`html_to_text` / `pin_to_text` / `pick_body` 是从真数据里量出来的
# （G4/G5/G6），所以本节的函数**不是**第二份实现，而是把 `_mm_*` 里"一条实体 → 一行"那一段
# 抽出来，让两个调用方（装载器的批量循环、`corpus.parse_raw`）调同一批函数。
#
# 必需字段的**清单只有一份**，策略是参数：批量装载**宽松**（没有 `id`/`author` 的行跳过，
# 理由"一条坏行不该掀掉整次载入"），单实体入库**严格**（缺就拒，理由"不许静默写一条字段
# 错位的行"）。错误对象 / 身份 / 类型 / 未登记字段四道闸只属于单实体入口
# （`project_payload`），它们的允许字段集来自同一份 `PLATFORM_KINDS`。

#: `missing` 的两种策略。**拼错当场报错**：静默退化成 `skip` 的后果是一条本该被拒的实体悄悄消失。
MISSING_POLICIES = ("skip", "raise")


def _missing_field(kind: str, field: str, policy: str) -> None:
    """必需字段缺席：按 `policy` 决定**跳过**（返回 `None`）还是**拒绝**。"""
    if policy not in MISSING_POLICIES:
        raise ValueError(f"missing 只能是 {MISSING_POLICIES}，收到 {policy!r}")
    if policy == "raise":
        raise ValueError(
            f"{kind} 的响应里缺 `{field}`：这一列是必需的（装载器对同样的行是**跳过**，"
            f"单实体入库是**拒绝**——不许静默写一条字段错位的行）。"
            f"若是平台改了字段名，把它登记进 `PLATFORM_FIELDS` / `PLATFORM_IGNORED` 之前"
            f"先想清楚这一列还能不能有值")
    return None


#: `user` 行的三个来源：详情页 0 < 列表投影 1 < 正文里捎带出来的 2。资料页只覆盖下面九列
#: （`_mm_users` 的 `ON CONFLICT DO UPDATE` 的 SET）：`answer_count` / `articles_count` /
#: `voteup_count` / `thanked_count` 只由列表投影提供——整行覆盖会让那四列在 80 个用户上悄悄
#: 变成 `NULL`，而行数一个不差（G6）。
USER_PROFILE_COLUMNS = ("url_token", "name", "headline", "gender", "is_org", "is_vip",
                        "follower_count", "detail_state", "depth")
#: 列表投影（`followees` / `followers` 的 `data[]`）能覆盖的列：比资料页多两个计数。
USER_LISTING_COLUMNS = ("url_token", "name", "headline", "gender", "is_org", "is_vip",
                        "follower_count", "answer_count", "articles_count",
                        "detail_state", "depth")


def user_columns(payload: dict, *, source: str = "profile") -> dict:
    """这次观测能说的那些 `user` 列（**部分行**：不含 `src_id`）。

    `source="profile"`（`members/{id}` 的资料响应）与 `"listing"`（列表里的用户对象）覆盖的
    列不同（见两个常量）。**返回的键是"这类观测能说的列"全集**：这次没给的写成 `None`——那是
    "这次没说"，**不是**"这一列现在是空的"（该不该覆盖已有值由 `merge_rows` 判：`None` 不覆盖
    已知值；要表达"清空"写空串 `""`）。批量装载把它 `merge_rows` 进已有行，单实体入库则由
    `corpus.ingest_raw` 与库里的活行合并。
    """
    if source == "profile":
        columns = dict.fromkeys(USER_PROFILE_COLUMNS)
        columns.update(depth=DEPTH_FULL, detail_state="full")
    elif source == "listing":
        columns = dict.fromkeys(USER_LISTING_COLUMNS)
        columns.update(depth=DEPTH_LIST, detail_state="list",
                       answer_count=payload.get("answer_count"),
                       articles_count=payload.get("articles_count"))
    else:
        raise ValueError(f"user 的来源只能是 'profile' / 'listing'，收到 {source!r}")
    vip = payload.get("vip_info") or {}
    columns.update({
        "url_token": payload.get("url_token"), "name": payload.get("name"),
        "headline": payload.get("headline"), "gender": payload.get("gender"),
        "is_org": int(bool(payload.get("is_org"))),
        "is_vip": int(bool(vip.get("is_vip"))),
        "follower_count": payload.get("follower_count"),
    })
    return columns


def project_user(payload: dict, *, source: str = "profile",
                 missing: str = "raise") -> dict | None:
    """一份平台用户对象 → 一整行 `user`（不含 `src_id`）。

    从空行（`_mm_user_row` 的默认值）起，再叠上 `user_columns` 这一次观测能说的列。资料响应
    里**通常没有** `follower_count`（爬虫的 profile 请求不带 `include`）⇒ 这一行里它是 `None`。

    ⚠️ 这条投影**不是**落盘的最终值：`corpus.ingest_raw` 会先读库里的活行再 `merge_rows`
    （D-97），所以"一份资料页响应"不会再抹掉列表投影给的粉丝数。投影只负责"这次观测说了
    什么"，合并只负责"已有值要不要留"。
    """
    user_id = payload.get("id")
    if not user_id:
        return _missing_field("user", "id", missing)
    row = _mm_user_row(str(user_id))
    row.update(user_columns(payload, source=source))
    return row


def project_question(payload: dict, *, missing: str = "raise") -> dict | None:
    """一份平台问题对象 → 一行 `question`（不含 `src_id`）。

    **今天的来源只有嵌套对象**（回答响应里的 `question`）：`questions/{id}` 这个端点实测 403
    （`scripts/crawl_zhihu.py` 的 `ROOT_SPEC` 注释）。所以它服务"装载器从回答里造问题行"与
    "`parse_raw` 吃一份单实体问题对象"两个调用方（后者在生产上不可达，判据用它做 M2 对拍）。
    """
    question_id = payload.get("id")
    if not question_id:
        return _missing_field("question", "id", missing)
    return {"title": payload.get("title") or "",
            "created_at": payload.get("created"),
            "updated_at": payload.get("updated_time")}


def answer_body(payload: dict, list_text: str | None) -> tuple[str, bool]:
    """规则 1 的**唯一**一处：`(正文, 列表版是否更长)`。

    `project_answer` 取第一格，装载器的 `answers_from_list` 读数取第二格——两处共用它，所以
    "哪一版算更完整"不会在两边分叉。单实体入库手上只有一份响应 ⇒ `list_text=None` ⇒ 详情版
    胜出（`pick_body` 的既有语义，不是特例）。
    """
    return pick_body(list_text, html_to_text(payload.get("content")))


def project_answer(payload: dict, *, list_text: str | None = None,
                   missing: str = "raise") -> dict | None:
    """一份平台回答对象 → 一行 `answer`（不含 `src_id`）。

    ⚠️ **`author_id` 取 `author.id`（32 位 hex 的 user_id），不是 `author.url_token`**：
    真库的 `answers.author_id` 就是这么存的。`created_at` / `updated_at` 是 `created_time` /
    `updated_time` 的**秒**级 epoch，缺席落 `0`（`… or 0`），而 `voteup_count` / `like_count` /
    `favorite_count` 缺席落 `None`——两档不同是装载器的既有口径，不是笔误。
    """
    answer_id = payload.get("id")
    if not answer_id:
        return _missing_field("answer", "id", missing)
    author_id = (payload.get("author") or {}).get("id")
    if not author_id:
        return _missing_field("answer", "author.id", missing)
    question = payload.get("question") or {}
    stats = (payload.get("reaction") or {}).get("statistics") or {}
    return {
        "question_id": int(question["id"]) if question.get("id") else None,
        "author_id": author_id,
        "body_text": answer_body(payload, list_text)[0],
        "body_html": payload.get("content"),
        "excerpt": payload.get("excerpt"),
        "created_at": payload.get("created_time") or 0,
        "updated_at": payload.get("updated_time") or 0,
        "voteup_count": payload.get("voteup_count"),
        "like_count": stats.get("like_count"),
        "favorite_count": stats.get("favorites"),
        "comment_count": payload.get("comment_count") or 0,
        "is_collapsed": 1 if payload.get("is_collapsed") else 0,
    }


def project_article(payload: dict, *, owner: str | None = None,
                    missing: str = "raise") -> dict | None:
    """一份平台文章对象 → 一行 `article`（不含 `src_id`）。

    `owner` 是**批量装载**才有的兜底（文件名里的 `<owner>__articles_p0.json`）：列表投影可能
    省略 `author`，而"谁的文章"在文件名里；单实体入库没有 owner ⇒ 缺 `author` 就拒。文章
    **没有正文**（设计文档 §1），`excerpt` 就是它的正文列（也是 `MM_VECTOR_TEXT`）。
    """
    article_id = payload.get("id")
    if not article_id:
        return _missing_field("article", "id", missing)
    author_id = (payload.get("author") or {}).get("id") or owner
    if not author_id:
        return _missing_field("article", "author.id", missing)
    stats = (payload.get("reaction") or {}).get("statistics") or {}
    return {"author_id": author_id, "title": payload.get("title"),
            "excerpt": payload.get("excerpt"),
            "created_at": payload.get("created") or 0,
            "updated_at": payload.get("updated") or 0,
            # 文章列表响应没有 `voteup_count`（爬虫的 include 里没有它）：这一列**恒 None**，
            # 不是"这次恰好缺"——装载器的行一直这么写。
            "voteup_count": None,
            "like_count": stats.get("like_count"),
            "favorite_count": stats.get("favorites"),
            "comment_count": payload.get("comment_count"),
            "is_paid": 1 if payload.get("paid_info") else 0}


def project_pin(payload: dict, *, owner: str | None = None,
                missing: str = "raise") -> dict | None:
    """一份平台想法对象 → 一行 `pin`（不含 `src_id`）。

    `content` 是**结构化块数组**，正文由 `pin_to_text` 拼 `own_text`（不是 `content` 里那些
    `[捂脸]` 之类的表情标记）。`owner` 的语义与 `project_article` 相同。
    """
    pin_id = payload.get("id")
    if not pin_id:
        return _missing_field("pin", "id", missing)
    author_id = (payload.get("author") or {}).get("id") or owner
    if not author_id:
        return _missing_field("pin", "author.id", missing)
    return {"author_id": author_id, "body_text": pin_to_text(payload.get("content")),
            "created_at": payload.get("created") or 0,
            "updated_at": payload.get("updated") or 0,
            "like_count": payload.get("like_count"),
            "comment_count": payload.get("comment_count"),
            "reaction_count": payload.get("reaction_count"),
            "repin_count": payload.get("repin_count"),
            "source_pin_id": payload.get("source_pin_id") or None,
            "state": payload.get("state"),
            "is_deleted": 1 if payload.get("is_deleted") else 0}


# ---------------------------------------------------------------- 允许/忽略的字段清单
#
# 分母是**实测的字段并集**（`data/crawl/raw/` 71812 个文件的键）：`user` 27、`question` 8、
# `answer` 35（详情版与列表版两种形状并起来）、`article` 22、`pin` 29。**读取 + 忽略必须恰好
# 覆盖这些**——少登记一个单实体闸就当场报错（那是要的：静默丢弃会让"这条数据缺了什么"
# 永远查不出来）。读取 = 投影真的会 `payload[...]` 的字段；忽略 = 明确**不携带**的平台字段。

_USER_FIELDS = frozenset({
    # `follower_count` 在 32811 条资料响应里一次都没出现（profile 请求不带 `include`），
    # 但它是读取字段：**若出现就照收**（装载器的资料页分支就是这么读的）。
    "id", "url_token", "name", "headline", "gender", "is_org",
    "vip_info", "follower_count", "type",
})
_USER_IGNORED = frozenset({
    # 展示/资料装饰
    "use_default_avatar", "avatar_url", "avatar_url_template", "headline_render", "ip_info",
    "project_count", "available_medals_count",
    # 账号标记
    "user_type", "is_advertiser", "is_realname", "org_verify_status", "has_applying_column",
    "is_new_rename", "has_agent_content",
    # 与 `vip_info` 并列的会员信息（`is_vip` 只看 `vip_info`）
    "kvip_info",
    # 平台协议位
    "url", "extra",
    # 风控/提示（`profile_punishment_reminds` 只在 457 条上出现）
    "ai_assistant_info", "profile_punishment_reminds",
})

_QUESTION_FIELDS = frozenset({"id", "title", "created", "updated_time", "type"})
_QUESTION_IGNORED = frozenset({"question_type", "relationship", "url"})

_ANSWER_FIELDS = frozenset({
    "id", "author", "question", "content", "excerpt", "created_time",
    "updated_time", "voteup_count", "comment_count", "is_collapsed",
    "reaction", "type",
})
_ANSWER_IGNORED = frozenset({
    # 展示/交互协议位
    "answer_type", "biz_ext", "content_need_truncated", "extras",
    "force_login_when_click_read_more", "is_copyable", "is_jump_native", "relationship",
    "url", "thumbnail", "is_navigator", "navigator_vote", "vote_next_step",
    "same_video_answers",
    # 内容形态（分段/卡片/播客/专栏）：正文本体是 `content`，这些是它的渲染提示
    "allow_segment_interaction", "segment_infos", "link_card_info", "podcast_audio_enter",
    "column",
    # 付费/声明元信息
    "paid_info", "creation_disclaimer", "catalog",
    # 推荐位
    "endorsements",
})

_ARTICLE_FIELDS = frozenset({
    "id", "author", "title", "excerpt", "created", "updated", "reaction",
    # `comment_count` 在 10791 条 article 对象里一次都没出现 ⇒ 这一列恒 `None`。
    "comment_count", "paid_info", "type",
})
_ARTICLE_IGNORED = frozenset({
    "article_type", "comment_permission", "content_need_truncated", "copyright_permission",
    "creation_disclaimer", "endorsements", "excerpt_title",
    "force_login_when_click_read_more", "image_url", "is_navigator", "navigator_vote",
    "url", "vote_next_step",
})

_PIN_FIELDS = frozenset({
    "id", "author", "content", "created", "updated", "like_count", "comment_count",
    "reaction_count", "repin_count", "source_pin_id", "state", "is_deleted", "type",
})
_PIN_IGNORED = frozenset({
    "admin_closed_comment", "annotation_detail", "comment_permission", "comments",
    "excerpt_title", "is_admin_close_repin", "location", "meet_reaction_guide_conditions",
    "origin_pin", "repin", "tag_specials", "tags", "upvoted_followees", "url",
    "view_permission", "virtuals",
})


class PlatformKind(NamedTuple):
    """一个 kind 的平台契约：**读取**哪些字段、**明确忽略**哪些、怎么投影、`type` 该是什么。"""

    fields: frozenset[str]
    ignored: frozenset[str]
    project: Callable[..., dict | None]
    platform_type: str


#: kind → 平台契约。**加一个 kind 只改这一处**（读取/忽略/投影/类型四样在同一个值里）。
PLATFORM_KINDS: dict[str, PlatformKind] = {
    "user": PlatformKind(_USER_FIELDS, _USER_IGNORED, project_user, "people"),
    "question": PlatformKind(_QUESTION_FIELDS, _QUESTION_IGNORED, project_question, "question"),
    "answer": PlatformKind(_ANSWER_FIELDS, _ANSWER_IGNORED, project_answer, "answer"),
    "article": PlatformKind(_ARTICLE_FIELDS, _ARTICLE_IGNORED, project_article, "article"),
    "pin": PlatformKind(_PIN_FIELDS, _PIN_IGNORED, project_pin, "pin"),
}

#: 机器可读的两份清单（spec §5.8 逐条对应；**从 `PLATFORM_KINDS` 派生**，不另存一份）。
PLATFORM_FIELDS: dict[str, frozenset[str]] = {kind: value.fields
                                              for kind, value in PLATFORM_KINDS.items()}
PLATFORM_IGNORED: dict[str, frozenset[str]] = {kind: value.ignored
                                               for kind, value in PLATFORM_KINDS.items()}


class ProjectedRow(dict):
    """一行投影 + **这次被忽略掉的未登记平台字段**（`ignored_fields`，升序元组，默认空）。

    为什么是 `dict` 的子类：既有调用方（`row["author_id"]` / `row == other` / `set(row)` /
    `json.dumps(row)` / `isinstance(values, dict)`）**一个字节都不用改**。

    为什么点名跟着返回值走："未知字段默认忽略"这条策略里**唯一不许的形态是静默**，而模块级
    "最后一次忽略了什么"是第二份真值（两次调用之间会串）。挂在返回值上就没有第二个入口：
    `corpus.parse_raw` 直接读它，CLI 把它打进输出。写路径不会把它吃掉——`put_row` 的形状门是 `isinstance(values, dict)`，落盘的是
    `_row_payload` 新构造的普通 dict。
    """

    def __init__(self, values, *, ignored_fields=()):
        super().__init__(values)
        self.ignored_fields = tuple(ignored_fields)


def project_payload(kind: str, src_id, payload: dict, *, strict_fields: bool = False,
                    ignored_out: list[str] | None = None) -> ProjectedRow:
    """**单实体入口**：一份平台响应 → 一行（不含 `src_id`）。四道闸，顺序钉死。

    1. **错误对象**（最先）：`{"error": {…}}` 且没有 `id` ⇒ 拒绝，消息带平台的 `code` /
       `name` / `message`（真实录制里"该账号已注销"、"该内容已被作者删除"就是这种）——把它们
       报成"不是 UTF-8 JSON"会把下一个动作指错地方。
    2. **身份**：`id` 必须存在，且 `EntityKey(kind, id) == EntityKey(kind, src_id)`——用身份
       模块归一后比，**不另立一套比较规则**。缺 `id` 而键**全是列名**时，那句错话里另给一句
       "这看起来是一份行投影"。
    3. **类型**：`type` 存在且与这个 kind 期望的值不同 ⇒ 拒绝（缺席不是矛盾）——挡住"端点
       返回了另一种实体而照写"，那会写出一行字段全错位的实体。
    4. **未登记字段**：`set(payload) - fields - ignored` 非空时按**策略**处置：
       `strict_fields=False`（**默认**）⇒ **忽略，但点名**（字段名进返回行的 `ignored_fields`，
       `ignored_out` 给了也一并写进去）：知乎新加的 `exposed_medal` 在 4.9 万份录制里 **0 命中**，
       而"未知字段一律拒绝"的实际效果是**平台每加一个字段、入库就全线挂掉**——抓外部不断演化
       的 API，未知字段是常态，不是错误。被忽略的字段值**一个都不进列**（"忽略"= 不携带）。
       `strict_fields=True` ⇒ **拒绝并逐条点名**，CLI 用 `--strict-fields` 打开。
       前 3 道闸是"这条响应不该被吃下"，与"平台新加了一个暂时不携带的字段"不是一回事。
    """
    contract = PLATFORM_KINDS.get(str(kind))
    if contract is None:
        raise ValueError(
            f"{kind} 没有平台字段映射（`PLATFORM_KINDS` 里没有它）：单实体入库只支持 "
            f"{' / '.join(sorted(PLATFORM_KINDS))}；自定义 schema 的 kind 走列名直通")
    if "error" in payload and "id" not in payload:
        error = payload.get("error") or {}
        raise ValueError(
            f"平台返回的是**错误对象**，不是 {kind}：code={error.get('code')!r} "
            f"name={error.get('name')!r} message={error.get('message')!r}——"
            "这条响应里没有实体（常见原因：账号已注销 / 内容已被作者删除）")
    raw_id = payload.get("id")
    if raw_id is None or raw_id == "":
        columns = set(MM_SCHEMA.get(str(kind), ()))
        hint = ""
        if payload and set(payload) <= columns:
            # 只可能是"把行投影当平台响应"：键全是列名（`author_id` / `body_text` / `src_id` …）。
            # 这一句必须在这里说：读到"缺 id"的人第一反应是"我明明有 src_id"。
            hint = ("。另外，这些键**全是行投影的列名**（"
                    f"{'、'.join(sorted(payload))}）——这看起来是一份「键是列名」的 payload，"
                    f"而 {kind} 的输入是**平台原始响应**（字段是 content / author / "
                    "created_time 这一套）。抓回来的原始响应才是这里的输入")
        raise ValueError(
            f"{kind} 的响应里缺 `id`：无法核对身份（key 给的是 {src_id!r}）。"
            f"没有 id 的响应不是一条实体{hint}")
    if EntityKey(str(kind), raw_id) != EntityKey(str(kind), src_id):
        raise ValueError(
            f"响应里的 id={raw_id!r} 与 key 的 {src_id!r} 不是同一个身份："
            "一条实体只能有一个身份（拒绝静默改 key）")
    platform_type = payload.get("type")
    if platform_type is not None and platform_type != contract.platform_type:
        raise ValueError(
            f"响应里的 type={platform_type!r} 不是 {kind} 该有的 "
            f"{contract.platform_type!r}：端点返回了另一种实体，照写会得到一行字段全错位的行")
    unknown = sorted(set(payload) - contract.fields - contract.ignored)
    if unknown and strict_fields:
        raise ValueError(
            f"{kind} 的响应里有**没登记**的平台字段：{', '.join(unknown)}——要么把它登记进 "
            "`PLATFORM_FIELDS`（这个字段要落列）或 `PLATFORM_IGNORED`（明确不携带，并写明理由），"
            "要么这份响应本来就不该被吃下（这是 `--strict-fields` 的档；默认档是**忽略但点名**）")
    if ignored_out is not None:
        ignored_out.extend(unknown)
    # 点名跟着返回值走：`ignored_fields` 是"这次没携带的字段"的唯一清单（默认档不许静默）。
    return ProjectedRow(contract.project(payload, missing="raise"),
                        ignored_fields=unknown)


def _mm_user_row(user_id: str, url_token=None, name=None, *, depth: int = DEPTH_BODY,
                 detail_state: str = "list", **fields) -> dict:
    row = {name_: None for name_ in MM_SCHEMA["user"] if name_ != "src_id"}
    row.update({"url_token": url_token, "name": name, "detail_state": detail_state,
                "depth": depth, "is_org": 0, "is_vip": 0, "found_via": None})
    row.update(fields)
    return row


def _mm_placeholder(users: dict[str, dict], user_id: str, url_token=None, name=None) -> None:
    """内存版的 `_insert_placeholder_user`：**已经有行就什么都不做**（`INSERT OR IGNORE`）。
    补行是硬约束（G2），变的只是"补"发生在内存里、而且只补一次。
    """
    if user_id in users:
        return
    users[user_id] = _mm_user_row(user_id, url_token, name, depth=DEPTH_BODY,
                                 detail_state="list")


def _mm_users(raw_dir: Path) -> dict[str, dict]:
    """用户表：三个来源合并成**一行**。合并规则与 SQL 路径**逐条一致**。

    两个容易抄错的地方（它们决定"逐行相同"这条判据能不能过）：1. 资料页那一条是
    `ON CONFLICT DO UPDATE`，SET 里**只有九列**——`answer_count` / `articles_count` /
    `voteup_count` / `thanked_count` **保持列表投影里的原值**；整行覆盖会让那四列在 80 个
    用户上悄悄变成 `NULL`，而行数一个不差。2. 补行在**资料页之后**且是 `OR IGNORE`，所以
    `depth` 的优先级是资料页 0 > 列表投影 1 > 补行 2。

    这里只看得见**这个 raw 目录**：一个子目录看不见的观测不等于"库里没有"，与库里活行的
    合并是下一步（`_merge_live_rows`）。
    """
    users: dict[str, dict] = {}
    for user_id, user in _listed_users(raw_dir).items():
        row = _mm_user_row(user_id)
        row.update(user_columns(user, source="listing"))
        users[user_id] = row

    for path in _glob(raw_dir, "profile_p0"):
        profile = read_json(path)
        if not isinstance(profile, dict) or not profile.get("id"):
            continue
        current = users.get(profile["id"]) or _mm_user_row(profile["id"])
        # **按列合并**（D-97）：资料页没说的列（`follower_count` 就是典型）**不许**把列表投影
        # 已经给出的值抹成 None。原来写的是 `current.update(...)`——整列覆盖，实测把 32,566 个
        # 抓过资料页的用户的粉丝数全抹掉了（方向与"抓得越全越好"完全相反）。
        current = merge_rows(current, user_columns(profile, source="profile"))
        users[profile["id"]] = current
    return users


def _merge_live_rows(store, users: dict[str, dict]) -> None:
    """把内存里算出来的 user 行与**库里的活行**按列合并（原地替换值）。

    为什么必须有：`put` 是整行替换 ⇒ 给一个**子目录**（增量、补抓的一批）装载时，子集里看不见
    的观测会被当成"这次没说"：`depth=0`/`full` 被写成 `1`/`list`、`follower_count` 被写成
    `None`。实测后果：全量库 `_scratch/p02/mm_full` 里 **245 行**「抓过资料页、行却是
    `depth=1`/`list`」。两条规则都由 `merge_rows` 判（`None` 不覆盖已知值 + 来源单调），所以
    "弱的一批"只能**补上**它真的看见的列，不能把已有行降级。

    位置在补行**之后**、且只对 `user`：补行造出来的行同样不许把库里 `depth=0` 的行降级；其它
    kind 的整行替换是既有语义（与 `corpus.MERGE_KINDS` 同一条）。
    """
    for user_id in list(users):
        key = EntityKey("user", user_id)
        users[user_id] = merge_rows(store.get_row(key), users[user_id])


def _mm_questions_and_answers(raw_dir: Path, users: dict[str, dict]):
    """问题 + 回答。行由 `project_question` / `project_answer` 造（规则 1 仍由 `pick_body` 判）。
    `answers_from_list` 由 `answer_body` 的第二格给——与 `project_answer` 取正文用的是**同一个
    函数**，所以"哪一版算更完整"不会在两边分叉。"""
    listing = _list_bodies(raw_dir)
    questions: dict[int, dict] = {}
    answers: dict[int, dict] = {}
    list_wins = 0
    for path in _glob(raw_dir, "answer_detail_p0"):
        answer = read_json(path)
        if not isinstance(answer, dict) or not answer.get("id"):
            continue
        question = answer.get("question") or {}
        if question.get("id"):
            # `missing="raise"` 在这里不可达：上面那句已经保证有 `id`。
            questions.setdefault(int(question["id"]), project_question(question))
        list_text = listing.get(str(answer["id"]))
        # 没有作者的行走不下去（`author_id NOT NULL` + 外键）⇒ 批量装载**跳过**。
        row = project_answer(answer, list_text=list_text, missing="skip")
        if row is None:
            continue
        author = answer.get("author") or {}
        _mm_placeholder(users, row["author_id"], author.get("url_token"), author.get("name"))
        list_wins += int(answer_body(answer, list_text)[1])
        answers[int(answer["id"])] = row
    return questions, answers, list_wins


def _mm_articles(raw_dir: Path, users: dict[str, dict]) -> dict[int, dict]:
    """文章。只有 `excerpt`，**没有正文**（设计文档 §1）。行由 `project_article` 造。

    作者缺席时退到**文件名里的 owner**（列表投影可以省略 `author`，而"谁的文章"在文件名里）
    ——`project_article(owner=…)` 的同一句话。没有 `id` 的项从"KeyError"变成**跳过**。
    """
    articles: dict[int, dict] = {}
    for path in _glob(raw_dir, "articles_p0"):
        owner = path.name.split("__")[0]
        for article in (read_json(path) or {}).get("data") or []:
            row = project_article(article, owner=owner, missing="skip")
            if row is None:
                continue
            author = article.get("author") or {}
            _mm_placeholder(users, row["author_id"], author.get("url_token"),
                            author.get("name"))
            articles[int(article["id"])] = row
    return articles


def _mm_pins(raw_dir: Path, users: dict[str, dict]) -> dict[int, dict]:
    """想法（正文是结构化块数组，见 `pin_to_text`）。行由 `project_pin` 造。

    `owner` 兜底与 `_mm_articles` 同一条规则；没有 `id` 的项同样**跳过**。
    """

    pins: dict[int, dict] = {}
    for path in _glob(raw_dir, "pins_p0"):
        owner = path.name.split("__")[0]
        for pin in (read_json(path) or {}).get("data") or []:
            row = project_pin(pin, owner=owner, missing="skip")
            if row is None:
                continue
            author = pin.get("author") or {}
            _mm_placeholder(users, row["author_id"], author.get("url_token"),
                            author.get("name"))
            pins[int(pin["id"])] = row
    return pins


def _mm_comments(raw_dir: Path, users: dict[str, dict]) -> dict[int, dict]:
    """评论。回答 id 从**文件名**取 —— 与关系侧同一条口径。

    三处必须与 `_load_comments`（关系侧那条路）**逐字对齐**，否则迁移的判据 3（与 SQLite
    oracle 逐行相同）会红：1. 回答 id 取 `path.name.split("__")[0]`（`comment_v5` 的响应里没有
    "我在哪条回答下"这个字段）；2. 正文 `html_to_text(c.get("content")) or ""`（**假值即空**，
    不做 strip）；3. **没有作者的行跳过**（关系库那边是 `NOT NULL` + 外键）。评论作者绝大多数
    是**从评论里新发现**的人，所以要 `_mm_placeholder` 补行，否则 `verify()` 会报缺口。
    """
    comments: dict[int, dict] = {}
    for path in sorted(raw_dir.glob("*__answer_comments_p*.json")):
        answer_id = path.name.split("__")[0]
        if not answer_id.isdigit():
            continue
        for c in (read_json(path) or {}).get("data") or []:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            author = c.get("author") or {}
            author_id = author.get("id")
            if not author_id:
                continue
            _mm_placeholder(users, author_id, author.get("url_token"), author.get("name"))
            comments[int(c["id"])] = {
                "answer_id": int(answer_id), "author_id": author_id,
                "body_text": html_to_text(c.get("content")) or "",
                "like_count": c.get("like_count"),
                "dislike_count": c.get("dislike_count"),
                "created_at": c.get("created_time") or 0,
                "child_comment_count": c.get("child_comment_count") or 0,
                "is_author": 1 if c.get("is_author") else 0}
    return comments


#: 每个 kind 的向量取哪一列文本（真数据里没有向量列，向量由 `embedding` 现算）；`user` 不在里面。
MM_VECTOR_TEXT: dict[str, str] = {"question": "title", "answer": "body_text",
                                  "article": "excerpt", "pin": "body_text",
                                  # 评论有正文 ⇒ 可向量化 ✓（`identity.VECTORIZABLE` 里也有它 ✓）。
                                  # "这条评论在说什么"正是混合查询会想按语义找的东西 ✓。
                                  "comment": "body_text"}


def load_all_multimodel(store, raw_dir: Path, *, embedding=None,
                        seal: bool = False) -> dict[str, int]:
    """把 `raw_dir` 装进 `MultiModelStore`，返回**七张表口径**的行数。**幂等**。

    与 SQL 路径的五点不同，每一点都是刻意的：1. **先合并、后写**：每个实体在内存里算出最终
    那一行，然后**一次 `put()`**。2. **`follows` 走 `put_edge`**：边的身份是复合键
    `(follower, followee)`（spec §3.2），不是 `follows` 表的 rowid，`put_edge` 同时落"边记录"
    与"两个端点的节点号"。3. **`contents` 是派生的**：它没有实体身份，所以不写、只在
    `contents_rows()` 里重算——**但它照样有判据**（逐行相同）。
    4. **"可向量化"按实体判，不按 kind 判**（**裁定①**，spec §6.2）：**没有任何文本**的实体
       没有东西可向量化 ⇒ 它**不写向量行**（走 `put_row`，而不是 `put(…, vector=None)`——
       后者对 `VECTORIZABLE` 的 kind 当场报错，而"这条实体本来就不欠向量"不是"半条实体"）。
       判"有没有文本"用的是装载器自己算向量用的那一列（`MM_VECTOR_TEXT`，**刻意不带行号**：
       本线为"坐标假"付过五次代价），且与 `contents_rows()` 那句 `if not body` 同一条口径。
    5. **默认不封存**（`seal=False`，**裁定②**，spec §5.3.2）：封存之后边段就不许再加边了
       （`GraphSegment.add_edge` 当场报错）⇒ 默认封存会让第二次装载撞上那面墙，所以封存是
       调用方的**显式**动作（`scripts/migrate_line5_task14.py` / `scripts/make_mm_demo.py`
       传 `seal=True`，而 `load_all` 那条分派路不传、也不接这个参数）。封的是"盘上已经有边段
       的那些关系"（`store.edge_relations()`）而不是 `EDGE_KINDS` 全体——给还没有边的关系顺手
       封存会**真的建出**一段空边段 + 两份空 CSR。返回值因此多一格 `seal_entries`。

    `embedding` 缺省**先看 `store` 自己声明的那个**，最后才是 `HashingEmbedding(dim=128)`：
    "用哪个模型"是调用方的选择，不该由载入器猜。这个顺序不是讲究，是**一致性**——
    `create_multimodel_store` 记进 `schema.json` 的名字与这里现算向量用的模型必须是同一个，
    否则盘上记的"库是谁建的"就是假话，而那句假话正是开库那道校验唯一的依据。
    """
    from sentidb.embedding.hashing import HashingEmbedding

    raw_dir = Path(raw_dir)
    if embedding is None:
        embedding = getattr(store, "embedding", None)
    model = HashingEmbedding(128) if embedding is None else embedding

    users = _mm_users(raw_dir)
    questions, answers, list_wins = _mm_questions_and_answers(raw_dir, users)
    articles = _mm_articles(raw_dir, users)
    pins = _mm_pins(raw_dir, users)
    comments = _mm_comments(raw_dir, users)
    edges = _follow_edges(raw_dir)
    for follower, followee in sorted(edges):
        # 与 SQL 路径同一条硬约束：端点先补行（G2）。多模型库里"补行"就是补一个
        # **有行投影的实体**——`follow` 自己只有图投影，光有边不产生 user 行。
        _mm_placeholder(users, follower)
        _mm_placeholder(users, followee)

    # 与库里的活行合并（D-97 的第二半）：位置必须在补行之后（见 `_merge_live_rows`）。
    _merge_live_rows(store, users)

    puts = 0
    #: **一批一次提交**（spec §4.6.1）：实体一批、边一批。改之前是 7410 + 4115 = **11525
    #: 笔 `commit.json`**（本机实测 337.4 秒），改之后是 **2 笔**；"一次提交 = 一个实体及其
    #: 全部投影"这条语义一个字没变，变的只是提交点的粒度。分两批是为了让"哪一半付了几笔"
    #: 在读数上看得见；"一个批必须能同时装实体与边"由 `tests/test_batch_commit.py` 钉着。
    entities: list = []
    for user_id, row in users.items():
        entities.append(PutOp(EntityKey("user", user_id), row))
        puts += 1
    for kind, table in (("question", questions), ("answer", answers),
                        ("article", articles), ("pin", pins),
                        ("comment", comments)):
        text_column = MM_VECTOR_TEXT[kind]
        #: 这个 kind 下**没有东西可向量化**的那些实体（裁定①：按**实体**判）。
        #: **这一份是唯一真值**：下面那道闸与逐实体选 `RowOp`/`PutOp` 都用它——同一个条件
        #: 在两处各判一遍，改一处漏另一处不会有任何东西报错，后果是"闸说没有文本"与"实际
        #: 把它们写成了有向量"两边不一致。
        textless = frozenset(src_id for src_id, row in table.items()
                             if not (row.get(text_column) or ""))
        if textless and store.vector_text.get(kind) != text_column:
            # 库上记的那份口径与这里要用的那份**对不上**（老库没有这一段 ⇒ 读作 `None`）：
            # "不写向量行"会让 `verify()` 把这一批实体报成缺口——写侧按 A 判、校验侧按 B
            # 放行，两句话都对不上还都不报错。所以**当场报错**（实体那一批在这个循环之后才
            # 写盘，所以这条报错先于任何写盘）。
            raise ValueError(
                f"这个库里 {kind} 的向量文本列**没有记下**（盘上记的是 "
                f"{store.vector_text.get(kind)!r}，这次装载用的是 {text_column!r}），"
                f"而这次要装 {len(textless)} 条**没有文本**的 {kind}（"
                # `frozenset` 没有稳定顺序 ⇒ 示例先排序 ✓（报错信息里给一个**稳定**的例子 ✓）。
                f"{', '.join(str(i) for i in sorted(textless)[:3])}"
                f"{'…' if len(textless) > 3 else ''}）。按裁定①它们**不写向量行**，"
                f"而这个库的校验器不知道该放行它们 ⇒ `verify()` 会把它们报成"
                f"缺 `vector`。请用 `create_multimodel_store()` 重建这个库"
                f"（它会把这份口径写进 schema.json），或者先把这些实体的文本补上")
        for src_id, row in table.items():
            key = EntityKey(kind, src_id)
            text = row.get(text_column) or ""
            if src_id in textless:          # **与上面那道闸同一份真值**
                # 裁定①：没有文本的实体不欠向量投影。走 `RowOp`（与 `put_row` 同形）而不是
                # `PutOp(…, vector=None)`——`put` 是"一个实体及其**全部**投影"的入口，对
                # `VECTORIZABLE` 的 kind 缺向量即报错（静默写出半条实体会让 I-MODEL 缺口看
                # 起来像"这条数据本来就没有向量"）。`RowOp` 在批里也是一个实体、会更新每一
                # 个索引，所以"一个实体一次提交"这条判据不变。
                # 已知边界：`RowOp` / `put_row` **不碰向量投影**，所以"文本原来有、这次空了"
                # 会留下那一条**旧向量**（同一份数据装两遍不受影响；清空文本要动向量段）。
                entities.append(RowOp(key, row))
            else:
                assert text, f"{kind} {src_id} 不在 textless 里却有没文本 ⇒ 两处判据漂了"
                vector = [float(x) for x in model.embed([text])[0]]
                entities.append(PutOp(key, row, vector))
            puts += 1
    # **实体那一批**：到这里才第一次写盘。
    store.put_many(entities)
    # **边那一批**：真库 4115 条边原来要付 4115 笔提交，现在一笔。
    store.put_many([EdgeOp("follow", follower, followee)
                    for follower, followee in sorted(edges)])

    # 封存（默认不封，见 docstring 第 5 点）：位置就在这里，上面那一句之后本函数再不动图侧。
    # 封存是**幂等**的（重建 CSR 再置标记），而未封存的库照样能接着 `put_edge`——这正是
    # 默认 `seal=False` 要保护的东西（判据见 `tests/test_loader_seal.py`）。
    seal_entries = 0
    if seal:
        for relation in store.edge_relations():
            seal_entries += store.seal_graph(relation)

    counts = multimodel_counts(store)
    counts["answers_from_list"] = list_wins
    counts["puts"] = puts
    counts["seal_entries"] = seal_entries
    return counts


def contents_rows(store) -> dict[int, tuple]:
    """多态正文表（`content_id → (owner_type, owner_id, body_text)`）——**派生读数**。

    口径与 `_load_contents` 逐条一致：只有非空的正文列才进这张表，且**先到先得**（SQL 那边
    是 `INSERT OR IGNORE`）。来源顺序也一样：回答 → 文章 → 想法。
    """
    out: dict[int, tuple] = {}
    for table, owner_type, column in MM_BODY_SOURCES:
        kind = MM_ROW_TABLES[table]
        for key, row in store.all_rows(kind):
            body = row.get(column)
            if not body:
                continue
            out.setdefault(row["src_id"], (owner_type, row["src_id"], body))
    return out


def multimodel_counts(store) -> dict[str, int]:
    """每一张表各自的**行数**（键与 `table_counts` 同集合，好逐表比）。

    键集合 = `MM_ROW_TABLES` 的键 + `follows` + `contents`（后两个是派生的）。**不能用
    `store.rows_in(kind)`**：它数的是**行号空间**（含已墓碑的行）——第一遍装载它恰好等于行数，
    而**同一个身份写第二遍之后它就翻倍**（`put` 是"换掉"：追加新行 + 给旧行记墓碑），会让
    "幂等"这条判据看起来在报一个**不存在**的重复。事实来源是 `all_rows`。
    """
    counts = {table: len(store.all_rows(kind)) for table, kind in MM_ROW_TABLES.items()}
    counts["follows"] = store.edge_count("follow")
    counts["contents"] = len(contents_rows(store))
    return counts


def table_counts(store: RelationalStore) -> dict[str, int]:
    """每张表各自的行数（键就是表名，**与 `schema.TABLES` 同集合**）。

    ⚠️ 这里曾经是**硬编码的七张表**，加第八张 `comments` 时当场暴露（少一张，而 docstring 说
    "同集合"）。所以**真的从 `schema.TABLES` 取**——再抄一份清单就一定会漂。
    """
    return {table: store.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in schema.TABLES}


def load_all(store, raw_dir: Path) -> dict[str, int]:
    """把 `raw_dir` 里的原始响应装进 `store`，返回每张表的行数。**幂等**。

    **输出目标由 `store` 的类型定**（见模块文档"两条写入路径"）：`MultiModelStore` ⇒
    `load_all_multimodel`（每条实体一次 `put()`）；`RelationalStore` ⇒ 下面这条路
    （`data/relational.db` 的现场）。
    """
    if isinstance(store, MultiModelStore):
        return load_all_multimodel(store, raw_dir)
    return _load_all_relational(store, raw_dir)


def _load_all_relational(store: RelationalStore, raw_dir: Path) -> dict[str, int]:
    """SQLite 那一条写入路径（未改动）。

    幂等的实现不是"先删库再建"（那样每次重跑都要 28 秒，中途炸掉还会留下半张表）：靠
    `INSERT OR IGNORE` / `INSERT OR REPLACE` + 主键，配合**一个事务**（`store.transaction()`）
    ——全成或全不成，所以"载入器跳到第 37 个文件时炸了"不会变成"载入成功但少一半数据"。

    外键的补行顺序是**硬约束**：`users` → `questions` → 正文三表 → `follows` → `comments`
    → `contents`。真实数据里关注边的端点经常只有 id，少补一行就少一批边。
    """
    raw_dir = Path(raw_dir)
    with store.transaction():
        _load_users(store, raw_dir)
        list_wins = _load_answers(store, raw_dir)
        _load_articles(store, raw_dir)
        _load_pins(store, raw_dir)
        _load_follows(store, raw_dir)
        _load_comments(store, raw_dir)
        _load_contents(store)
    counts = table_counts(store)
    # 规则 1 的现场读数：真实数据上应当是 0~1 条（"1.0% 的 14 条是列表版截断"，
    # 那 14 条恰好都该由**详情版**赢）。挂进返回值好让脚本与用例都能看见它。
    counts["answers_from_list"] = list_wins
    return counts
