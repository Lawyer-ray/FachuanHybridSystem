"""``_probe_platform_via_http``：未知域名平台的「一次普通 HTTP GET」静态探针。

## 为什么要有这套测试

未知域名的平台识别以前一律靠开浏览器做结构探测：秒级启动 + 常驻内存，还要求本机
真的装着 Chromium 二进制。可这些平台「我是谁」的痕迹大多直接写在服务端返回的 HTML
或跳转后的最终 URL 里（一张网的 ``getwslistbysdbhnew``、短信入口的 ``/hb/msg=``、
简易送达页里的 ``sifayun.com``……），一次静态 GET 就能读到，不必开浏览器。

探针的价值全在两点，这里逐条锁死：

- **绝不外抛**：它只是识别链的第二层，网络层失败必须返回 ``None``，把决定权交给后面
  的浏览器结构探测兜底；抛异常会把整条兜底链一起打断。
- **绝不猜错**：特征映射和判定顺序都写死在代码里，改顺序就等于改契约。猜错平台会让
  子爬虫拿着别的平台的页面去解析。

所有用例都 patch 掉 ``main.court_client``——探针本身会发真实请求，测试里一次都不许发。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import httpx
import pytest

from apps.automation.services.scraper.scrapers.court_document import main as court_document_main

#: 探针入参：一个域名不在已知名单里的法院站点链接。
_TARGET_URL = "https://unknown-court.example.com/notice/abc"


def _probe(*, html: str = "", final_url: str = _TARGET_URL, get_error: Exception | None = None) -> str | None:
    """用 patch 出来的 ``court_client`` 跑一次探针；``get_error`` 模拟网络层失败。

    返回探针的平台标识（``jysd``/``daolv``/``zxfw``/``sfdw``/``gdems``）或 ``None``。
    """
    response = MagicMock()
    response.url = final_url
    response.text = html
    client = MagicMock()
    if get_error is None:
        client.get.return_value = response
    else:
        client.get.side_effect = get_error

    with patch.object(court_document_main, "court_client") as mock_court_client:
        mock_court_client.return_value.__enter__.return_value = client
        platform = court_document_main._probe_platform_via_http(_TARGET_URL)

    # 探针只发一次 GET；follow_redirects 是必须的，跳转后的 final_url 里才有平台特征
    mock_court_client.assert_called_once_with(follow_redirects=True, timeout=20.0)
    client.get.assert_called_once_with(_TARGET_URL)
    return platform


class TestJysdProbe:
    """简易送达：``sifayun.com`` 出现在最终 URL 或 HTML 里都算命中。"""

    def test_final_url_contains_sifayun(self) -> None:
        assert _probe(final_url="https://sd.sifayun.com/#/notice/detail") == "jysd"

    def test_html_contains_sifayun(self) -> None:
        assert _probe(html="<iframe src='https://sd.sifayun.com/notice?id=1'></iframe>") == "jysd"


class TestDaolvProbe:
    """道律「司法送达网」：``/hb/msg=`` 短信入口 或 ``/sfsddz`` 账号入口。"""

    @pytest.mark.parametrize(
        "final_url",
        ["https://daolv-entry.example.com/hb/msg=889900", "https://daolv-entry.example.com/sfsddz/login"],
        ids=["hb-msg-sms-entry", "sfsddz-account-entry"],
    )
    def test_final_url_hits_daolv(self, final_url: str) -> None:
        assert _probe(final_url=final_url) == "daolv"


class TestZxfwProbe:
    """人民法院在线服务网：HTML 里的 ``getwslistbysdbhnew`` 接口名。"""

    def test_html_contains_getwslistbysdbhnew(self) -> None:
        # 服务端 HTML 大小写不定，探针先把内容 lower() 再比
        assert _probe(html="<script>$.post('/api/GetWsListBySdbhNew', {fydm: '350100'})</script>") == "zxfw"


class TestSfdwProbe:
    """司法送达网：``checkyzm`` 与 ``wslist`` 两个方法名必须同时出现（与关系）。"""

    def test_html_contains_both_markers(self) -> None:
        assert _probe(html="<script>function checkyzm(){}</script><script>function wslist(){}</script>") == "sfdw"

    @pytest.mark.parametrize(
        "html",
        ["<script>function checkyzm(){}</script>", "<script>function wslist(){}</script>"],
        ids=["only-checkyzm", "only-wslist"],
    )
    def test_single_marker_is_not_enough(self, html: str) -> None:
        assert _probe(html=html) is None


class TestGdemsProbe:
    """广东电子送达：确认按钮 ``#submit-btn`` 或打包下载入口 ``downloadpackclass``。"""

    @pytest.mark.parametrize(
        "html",
        [
            "<a class='downloadpackclass' href='/down/pack.zip'>打包下载</a>",
            # 探针比对的是 CSS 选择器字面量 ``#submit-btn``，不是 id 属性值
            "<script>$('#submit-btn').on('click', submit)</script>",
        ],
        ids=["downloadpackclass", "submit-btn"],
    )
    def test_html_hits_gdems(self, html: str) -> None:
        assert _probe(html=html) == "gdems"


class TestProbeMisses:
    """探针认不出来或拿不到内容时的行为。"""

    def test_no_known_feature_returns_none(self) -> None:
        assert _probe(html="<html><body><h1>送达公告</h1></body></html>") is None

    def test_network_error_is_caught_and_returns_none(self) -> None:
        """DNS/拒连这类网络层失败绝不外抛：交给浏览器结构探测兜底。"""
        assert _probe(get_error=httpx.ConnectError("connection refused")) is None


@pytest.mark.parametrize(
    ("html", "final_url", "expected"),
    [
        # sifayun 是 HTML 特征、/hb/msg= 是 URL 特征，但 jysd 在代码里先判 → jysd 胜出：
        # 说明判定顺序按代码写死的先后，不是「URL 特征一律优先」
        (
            "<script src='https://sd.sifayun.com/x.js'></script>",
            "https://entry.example.com/hb/msg=889900",
            "jysd",
        ),
        # 同一页既像道律（URL 的 /hb/msg=）又像一张网（HTML 的 getwslistbysdbhnew）→ daolv
        (
            "<script>$.post('/api/getwslistbysdbhnew')</script>",
            "https://entry.example.com/hb/msg=889900",
            "daolv",
        ),
        # 一张网的接口名与司法送达网的两个方法名同时出现 → zxfw
        (
            "<script>$.post('/api/getwslistbysdbhnew');function checkyzm(){}function wslist(){}</script>",
            _TARGET_URL,
            "zxfw",
        ),
        # 司法送达网的两个方法名与广东电子送达的打包下载入口同时出现 → sfdw
        (
            "<script>function checkyzm(){}function wslist(){}</script>"
            "<a class='downloadpackclass' href='/down/pack.zip'>打包下载</a>",
            _TARGET_URL,
            "sfdw",
        ),
    ],
    ids=[
        "html-sifayun-beats-url-daolv",
        "url-daolv-beats-html-zxfw",
        "zxfw-beats-sfdw-markers",
        "sfdw-beats-gdems-marker",
    ],
)
def test_priority_order_is_fixed(html: str, final_url: str, expected: str) -> None:
    """顺序即契约：jysd → daolv → zxfw → sfdw → gdems，谁先命中谁返回。

    调整这个顺序就是调整契约（同一页面可能同时具备多个平台的特征），
    必须同步改这条断言，而不是让探针的结论随重构漂移。
    """
    assert _probe(html=html, final_url=final_url) == expected
