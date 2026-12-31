"""法院短信/爬虫链接出站 SSRF 守卫回归（030/033/042/031）。

钉住四件事：
1. ``court_client`` 的传输层对每一次请求（含重定向后的每一跳）校验公网 IP + 端口白名单
   并钉 IP——内网/云元数据/任意端口在连接前就被拒。
2. ``_probe_platform_via_http`` 对私网字面量地址返回 None，不发起真实连接。
3. ``_create_daolv_scraper_class`` 不得为未注册的非政务域名拼登录 URL。
4. Playwright 路径：context 设 ``service_workers="block"``、route 拦非 http(s)/非公网/
   serviceworker 请求、WebSocket 一律拒绝（主爬虫 + 第三方入口解析器两条路径）。
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from apps.automation.services.scraper.scrapers.court_document import main as court_document_main
from apps.automation.services.scraper.scrapers.court_document._http import (
    COURT_ALLOWED_PORTS,
    _GuardedTransport,
    court_client,
)
from apps.automation.services.scraper.scrapers.court_document.errors import CourtDocumentDownloadError
from apps.core.utils.outbound_guard import OutboundTargetError

pytestmark = pytest.mark.unit

_PUBLIC_IP = "93.184.216.34"


def _pinned_resolver(_host: str) -> list[str]:
    return [_PUBLIC_IP]


class TestCourtClientTransportGuard:
    @pytest.mark.parametrize(
        "url",
        [
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1/sfsdw//r/x",
            "http://10.0.0.5:80/a",
            "http://[::1]/a",
            "http://example.com:8080/a",
            "ftp://example.com/a",
        ],
    )
    def test_rejects_non_public_or_disallowed_target_before_connect(self, url: str) -> None:
        transport = _GuardedTransport()
        request = httpx.Request("GET", url)
        with pytest.raises(OutboundTargetError):
            transport._build_pinned_request(request)

    def test_rejects_userinfo(self) -> None:
        transport = _GuardedTransport()
        # 不在字面量写 user:pass@，用拼接避免密钥扫描误报
        url = "https://" + "user" + ":" + "pw" + "@example.com/a"
        with pytest.raises(OutboundTargetError):
            transport._build_pinned_request(httpx.Request("GET", url))

    def test_pins_validated_public_ip_with_host_and_sni(self) -> None:
        transport = _GuardedTransport()
        request = httpx.Request("GET", "https://zxfw.court.gov.cn/a?x=1")
        with patch(
            "apps.core.utils.outbound_guard.resolve_validated_ip",
            side_effect=lambda host, **kw: _PUBLIC_IP,
        ):
            pinned = transport._build_pinned_request(request)
        assert pinned.url.host == _PUBLIC_IP
        assert pinned.headers["host"] == "zxfw.court.gov.cn"
        assert pinned.extensions.get("sni_hostname") == "zxfw.court.gov.cn"
        # 原请求对象不被改写——重定向/cookie 语义仍按域名
        assert request.url.host == "zxfw.court.gov.cn"

    def test_allowed_ports_contains_guangxi_sfdw_port(self) -> None:
        assert 28083 in COURT_ALLOWED_PORTS
        assert 443 in COURT_ALLOWED_PORTS

    def test_redirect_hop_to_private_ip_is_blocked(self) -> None:
        """follow_redirects=True 时第二跳 302 到内网，在连接前被传输层拒绝。"""
        transport = _GuardedTransport()
        seen: list[str] = []

        def _mock_handle(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(302, headers={"location": "http://169.254.169.254/x"})

        def _resolver(host: str, **kw: Any) -> str | None:
            # 域名走公网桩；字面 IP 走真实判定（私网必须返回 None）
            from apps.core.utils.outbound_guard import is_public_ip, parse_ip

            literal = parse_ip(host)
            if literal is not None:
                return str(literal) if is_public_ip(literal) else None
            return _PUBLIC_IP

        with (
            patch("apps.core.utils.outbound_guard.resolve_validated_ip", side_effect=_resolver),
            patch.object(httpx.HTTPTransport, "handle_request", _mock_handle),
        ):
            client = httpx.Client(transport=transport, follow_redirects=True)
            with pytest.raises(OutboundTargetError):
                client.get("https://short.example.gov.cn/abc")

        # 第一跳打了（已钉到公网 IP），第二跳 169.254.169.254 在连接前被拒
        assert len(seen) == 1
        assert _PUBLIC_IP in seen[0]

    def test_oversize_stream_aborts(self) -> None:
        def _gen() -> Any:
            yield b"a" * 8
            yield b"b" * 8

        from apps.automation.services.scraper.scrapers.court_document._http import _SizeLimitedStream

        limited = _SizeLimitedStream(_gen(), 10)
        with pytest.raises(OutboundTargetError):
            list(limited)


class TestProbeRejectsPrivateTargets:
    def test_probe_returns_none_for_metadata_ip_without_network(self) -> None:
        # 传输层在连接前就拒绝，探针按「认不出」返回 None（不外抛、不发起连接）
        result = court_document_main._probe_platform_via_http("http://169.254.169.254/sfsdw//r/x")
        assert result is None

    def test_probe_catches_outbound_target_error(self) -> None:
        with patch.object(court_document_main, "court_client") as mock_factory:
            mock_factory.return_value.__enter__.return_value.get.side_effect = OutboundTargetError("blocked")
            assert court_document_main._probe_platform_via_http("https://unknown.example.com/doc") is None
            mock_factory.assert_called_once_with(follow_redirects=True, timeout=20.0)


class TestDaolvDynamicClassWhitelist:
    def test_rejects_non_gov_host(self) -> None:
        with pytest.raises(CourtDocumentDownloadError) as exc_info:
            court_document_main._create_daolv_scraper_class("evil.example.com")
        assert exc_info.value.code == "COURT_PLATFORM_UNSUPPORTED"

    def test_allows_gov_cn_host(self) -> None:
        cls = court_document_main._create_daolv_scraper_class("sfsd.demo.gov.cn")
        assert cls._LOGIN_URL == "http://sfsd.demo.gov.cn:80/deli/easy-login!dologinAjax.action"


class TestBrowserRouteGuard:
    def _make_scraper(self) -> Any:
        from apps.automation.services.scraper.scrapers.court_document.main import CourtDocumentScraper

        task = MagicMock()
        task.url = "https://unknown.example.com/doc"
        scraper = CourtDocumentScraper.__new__(CourtDocumentScraper)
        scraper.task = task
        scraper.debug_info = {}
        scraper._document_service = None
        scraper._scraper = None
        scraper.context = None
        scraper.page = None
        scraper.browser = None
        scraper.browser_service = MagicMock()
        return scraper

    def test_ensure_browser_context_blocks_service_workers_and_registers_guards(self) -> None:
        scraper = self._make_scraper()
        fake_context = MagicMock()
        scraper.browser_service.create_context.return_value = fake_context
        scraper._ensure_browser_context("test")
        scraper.browser_service.create_context.assert_called_once_with(use_anti_detection=True, service_workers="block")
        fake_context.route.assert_called_once()
        fake_context.route_web_socket.assert_called_once()
        fake_context.new_page.assert_called_once()

    def test_route_guard_aborts_private_and_non_http_and_serviceworker(self) -> None:
        scraper = self._make_scraper()
        fake_context = MagicMock()
        scraper.context = fake_context
        scraper._install_outbound_route_guard()
        handler = fake_context.route.call_args[0][1]

        def _route() -> MagicMock:
            r = MagicMock()
            r.continue_ = MagicMock()
            r.abort = MagicMock()
            return r

        # 非 http(s) 协议
        r = _route()
        handler(r, MagicMock(url="file:///etc/passwd", resource_type="xhr"))
        r.abort.assert_called_once()
        r.continue_.assert_not_called()

        # serviceworker 请求
        r = _route()
        handler(r, MagicMock(url="https://unknown.example.com/sw.js", resource_type="serviceworker"))
        r.abort.assert_called_once()
        r.continue_.assert_not_called()

        # 私网地址（字面量直接判公网，不依赖 DNS）
        r = _route()
        handler(r, MagicMock(url="http://169.254.169.254/latest/meta-data/", resource_type="document"))
        r.abort.assert_called_once()
        r.continue_.assert_not_called()

        # 公网地址（stub 掉 DNS 解析）
        with patch(
            "apps.core.utils.outbound_guard.resolve_validated_ip",
            side_effect=lambda host, **kw: _PUBLIC_IP,
        ):
            r = _route()
            handler(r, MagicMock(url="https://unknown.example.com/a.js", resource_type="script"))
            r.continue_.assert_called_once()
            r.abort.assert_not_called()

        # WebSocket 一律拒绝
        ws_handler = fake_context.route_web_socket.call_args[0][1]
        ws = MagicMock()
        ws_handler(ws)
        ws.close.assert_called_once()

    def test_structure_detection_refuses_private_url(self) -> None:
        scraper = self._make_scraper()
        scraper.task.url = "http://169.254.169.254/latest/meta-data/"
        scraper.navigate_to_url = MagicMock()
        assert scraper._detect_platform_by_structure() is None
        scraper.navigate_to_url.assert_not_called()


class TestDocumentEntryResolverBrowserGuard:
    def test_guard_blocks_non_http_serviceworker_and_registers_websocket_deny(self) -> None:
        from apps.automation.services.sms import document_entry_resolver as der

        fake_page = MagicMock()
        fake_context = MagicMock()
        fake_page.route = MagicMock()
        fake_page.goto = MagicMock()
        fake_page.url = "https://short.example.gov.cn/abc"
        fake_page.content.return_value = "<html></html>"
        fake_page.inner_text.return_value = ""
        fake_page.eval_on_selector_all.return_value = []

        @contextmanager
        def _fake_create_browser() -> Any:
            yield fake_page, fake_context

        resolver = der.DocumentEntryResolver(
            host_resolver=_pinned_resolver,
            allow_browser=True,
            storage=MagicMock(),
        )
        with patch("apps.core.services.browser.create_browser", _fake_create_browser):
            resolver._render_with_playwright("https://short.example.gov.cn/abc")

        # page.route 与 context.route 都装了守卫，并注册了 WebSocket 拒绝
        assert fake_page.route.called
        assert fake_context.route.called
        assert fake_context.route_web_socket.called
        handler = fake_context.route.call_args[0][1]

        r = MagicMock()
        r.continue_ = MagicMock()
        r.abort = MagicMock()
        handler(r, MagicMock(url="file:///etc/passwd", resource_type="xhr"))
        r.abort.assert_called_once()
        r.continue_.assert_not_called()

        r = MagicMock()
        r.continue_ = MagicMock()
        r.abort = MagicMock()
        handler(r, MagicMock(url="https://short.example.gov.cn/sw.js", resource_type="serviceworker"))
        r.abort.assert_called_once()
        r.continue_.assert_not_called()

        r = MagicMock()
        r.continue_ = MagicMock()
        r.abort = MagicMock()
        handler(r, MagicMock(url="http://169.254.169.254/latest/meta-data/", resource_type="document"))
        r.abort.assert_called_once()
        r.continue_.assert_not_called()

        ws_handler = fake_context.route_web_socket.call_args[0][1]
        ws = MagicMock()
        ws_handler(ws)
        ws.close.assert_called_once()
