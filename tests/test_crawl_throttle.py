"""403 的**两种**含义必须分开 —— 分开之前，风控节流会把爬虫按死 ✗。

## 现场（2026-10-13）

同一条 cookie：爬虫抓了 ~20 个 profile（全 200 ✓）⇒ 下一个请求 **403 code 10003** ✗
⇒ 旧代码把它当"cookie 失效"⇒ **整轮中止** ✗；而我**随后用同一个 cookie 再探** ⇒ **200** ✓✓。

⇒ 那不是失效 ✓，是**按条数计的节流** ✓（换新 cookie 一样 ✓，把间隔从 1.5 秒放到 2 秒
只是**推迟** ✓）⇒ 处置必须是**退避后继续** ✓，否则每两分钟白跑一轮 ✗。

## 这里测什么

只有**分类**这一个纯函数 ✓ —— 「退避之后真的继续了」那另一半是**行为** ✓，
它的证据是**真实运行**（跑起来看它挨过一次 10003 之后还在抓 ✓），不是单元测试 ✗。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def _load():
    spec = importlib.util.spec_from_file_location(
        "crawl_zhihu_for_test", ROOT / "scripts" / "crawl_zhihu.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cz():
    return _load()


#: ① 登录态被撤的真实响应（2026-10-12 12:42 停下的那一次 ✓）
AUTH_BODY = (b'{"error":{"need_login":true,'
             b'"redirect":"https://www.zhihu.com/account/unhuman?type=U4E3Z1&need_login=true"}}')

#: ② 风控节流的真实响应（2026-10-13 10:10 / 10:13 两次停下的那一次 ✓）
THROTTLE_BODY = ('{"error":{"message":"请求参数异常，请升级客户端后重试。","code":10003}}'
                 ).encode("utf-8")


def test_the_login_revoked_403_stops_the_round(cz):
    """带 `need_login` / `unhuman` ⇒ **真失效** ✓ ⇒ 必须中止整轮 ✓（这条原来就是对的 ✓）。"""
    assert cz.classify_403(AUTH_BODY) == "auth"


def test_the_throttle_403_does_not_stop_the_round(cz):
    """`code 10003` ⇒ **不是失效** ✗ ⇒ 必须退避继续 ✓。

    ⚠️ 这一条就是这次修复的**全部内容** ✓ —— 把 `"throttle"` 改成 `"auth"`
    （或者把两个返回值调换 ✓）这条立刻红 ✓。
    """
    assert cz.classify_403(THROTTLE_BODY) == "throttle"


def test_an_unknown_403_is_treated_as_throttle(cz):
    """**未知的 403 判成节流** ✓ —— 这是**刻意**的 ✓。

    理由：把它当中止 ⇒ 爬虫**停着不动** ✗（更坏的一边 ✓）；
    而"无脑重试"那条错路的出口由 `THROTTLE_GIVE_UP` 管着 ✓（连续太多次就认输 ✓）。
    """
    assert cz.classify_403(b'{"error":{"code":99999}}') == "throttle"
    assert cz.classify_403(b"") == "throttle"
    assert cz.classify_403(b"<html>502</html>") == "throttle"


def test_the_backoff_parameters_are_sane(cz):
    """退避参数要**真的能退** ✓：第一次不能太短 ✗、上限不能太大 ✗、认输次数要有限 ✓。"""
    # ⚠️ 2026-10-13：用户把档从"保守"换成"激进"（45/300 → 12/90 ✓）⇒
    # 下面这两个区间跟着放宽 ✓ —— 但**下界仍然存在** ✓：退避太短就等于没退 ✓。
    assert 5 <= cz.THROTTLE_FIRST <= 120, "第一次退避太短（等于没退）或太长（一轮卡住）✗"
    assert cz.THROTTLE_CAP >= cz.THROTTLE_FIRST, "上限比第一次还小 ⇒ 那不叫退避 ✗"
    assert cz.THROTTLE_CAP <= 600, "上限太大 ⇒ 一轮会卡住不动 ✓"
    assert 3 <= cz.THROTTLE_GIVE_UP <= 20, "认输次数要有限 ✓（否则会永远退避下去 ✗）"
    # 从开始退避到认输的总时长（报告里引的就是这个数量级 ✓）：
    # 激进档约 9 分钟 ✓、保守档约 25 分钟 ✓ —— 两者都该落在"几分钟到一小时"里 ✓。
    total = 0.0
    for i in range(cz.THROTTLE_GIVE_UP):
        total += min(cz.THROTTLE_FIRST * (2 ** i), cz.THROTTLE_CAP)
    assert 120 <= total <= 3600, f"从开始退避到认输要 {total:.0f} 秒"
