"""第三方文书入口解析（短链 / 二维码页）回归测试 —— 全离线。

被测：`apps/automation/services/sms/document_entry_resolver.py`

这里钉住四件事，每一件都对应一种真实事故形态：

1. **SSRF 逐跳拦截**：短链 302 到 `127.0.0.1` / `169.254.169.254` / 私网必须当场断，且
   不是只查第一个 URL。
2. **两段式分工**：静态页里写了直链就别起浏览器（贵）；JS 注入的页面必须渲染后才拿得到
   （实测 `qr61.cn` 原始 HTML 里 0 个 pdf 字符串）。
3. **取不到不抛异常**：返回 `ok=False` + 原因，让短信主线继续走，并让人知道该人工上传。
4. **落盘不互相覆盖**：文件名带内容哈希——同名不同内容必须并存（"第二轮冻结"的告知书
   不能替掉"第一轮"的）。

全程不碰网络（`httpx.MockTransport`）、不碰磁盘（内存 storage）、不起浏览器（假 renderer），
也不碰数据库。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from django.conf import settings

from apps.automation.services.sms.document_entry_resolver import (
    MAX_HOPS,
    DocumentEntryResolver,
    EntryResolutionError,
    _document_filename,
    _extract_document_links,
    _mask,
    _RenderedPage,
    is_public_ip,
    validate_outbound_url,
)

pytestmark = pytest.mark.unit

PUBLIC_IP = "93.184.216.34"
_HOP = "https://short.example.gov.cn/abc"


def _public_resolver(_host: str) -> Sequence[str]:
    return [PUBLIC_IP]


class _MemStorage:
    """最小内存 storage：只实现 resolver 用到的那一个方法。"""

    def __init__(self) -> None:
        self.saved: dict[str, bytes] = {}

    def save(self, name: str, content: Any) -> str:
        self.saved[name] = content.read()
        return name


def _client_factory(handler: Any) -> Any:
    transport = httpx.MockTransport(handler)

    def factory() -> httpx.Client:
        return httpx.Client(transport=transport, follow_redirects=False, trust_env=False)

    return factory


def _resolver(
    handler: Any, *, renderer: Any = None, allow_browser: bool = False
) -> tuple[DocumentEntryResolver, _MemStorage]:
    storage = _MemStorage()
    resolver = DocumentEntryResolver(
        client_factory=_client_factory(handler),
        renderer=renderer,
        host_resolver=_public_resolver,
        allow_browser=allow_browser,
        storage=storage,
    )
    return resolver, storage


PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n%%EOF\n"


# ───────────────────────── SSRF ─────────────────────────


class TestPublicIp:
    @pytest.mark.parametrize(
        "raw", ["127.0.0.1", "10.1.2.3", "192.168.1.1", "172.16.0.1", "169.254.169.254", "::1", "0.0.0.0"]
    )
    def test_rejects_non_public(self, raw: str) -> None:
        assert is_public_ip(raw) is False

    @pytest.mark.parametrize("raw", ["93.184.216.34", "8.8.8.8"])
    def test_accepts_public(self, raw: str) -> None:
        assert is_public_ip(raw) is True

    def test_garbage_is_not_public(self) -> None:
        assert is_public_ip("not-an-ip") is False


class TestOutboundUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1/a",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/a",
            "ftp://example.gov.cn/a",
            "https://user:pass@example.gov.cn/a",  # pragma: allowlist secret（假凭据，测的是 userinfo 必须被拒）
            "https://example.gov.cn:8080/a",
            "https:///nohost",
        ],
    )
    def test_rejects_bad_urls(self, url: str) -> None:
        with pytest.raises(EntryResolutionError):
            validate_outbound_url(url, resolver=_public_resolver)

    def test_rejects_hostname_resolving_to_private(self) -> None:
        with pytest.raises(EntryResolutionError):
            validate_outbound_url("https://evil.example/a", resolver=lambda _h: ["10.0.0.5"])

    def test_rejects_when_any_address_is_private(self) -> None:
        """DNS round-robin 里夹一个内网地址也要拒——这是绕过逐跳校验的常见手法。"""
        with pytest.raises(EntryResolutionError):
            validate_outbound_url("https://evil.example/a", resolver=lambda _h: [PUBLIC_IP, "127.0.0.1"])

    def test_rejects_unresolvable(self) -> None:
        with pytest.raises(EntryResolutionError):
            validate_outbound_url("https://nope.example/a", resolver=lambda _h: [])

    @pytest.mark.parametrize(
        "raw",
        [
            "192.88.99.1",  # 6to4 中继任播（已废弃，弱 is_global 曾判 True）
            "2001:20::1",  # ORCHIDv2（非全局路由）
            "fec0::1",  # 已废弃 site-local
            "64:ff9b::7f00:1",  # NAT64 well-known prefix 内嵌 127.0.0.1
            "::ffff:127.0.0.1",  # IPv4-mapped IPv6
            "::ffff:0:a00:1",  # IPv4-translated IPv6（内嵌 10.0.0.1）
        ],
    )
    def test_rejects_special_ranges_blocked_by_shared_guard(self, raw: str) -> None:
        """R2-01：弱 ``is_global`` 口径漏掉的特殊段必须由共享 BLOCKED_NETS 拦下。"""
        assert is_public_ip(raw) is False
        with pytest.raises(EntryResolutionError):
            validate_outbound_url(f"https://[{raw}]/a" if ":" in raw else f"https://{raw}/a")

    def test_rejects_hostname_resolving_to_blocked_special_range(self) -> None:
        with pytest.raises(EntryResolutionError):
            validate_outbound_url("https://alias.example/a", resolver=lambda _h: ["192.88.99.1"])
        with pytest.raises(EntryResolutionError):
            validate_outbound_url("https://alias.example/a", resolver=lambda _h: ["64:ff9b::7f00:1"])

    def test_returns_pinned_target_parts(self) -> None:
        """返回值必须携带可钉 IP 的请求部件（pinned_url / Host / SNI），供请求层消除 rebinding。"""
        target = validate_outbound_url("https://short.example.gov.cn/abc?x=1", resolver=_public_resolver)
        assert target.pinned_ip == PUBLIC_IP
        assert target.pinned_url == f"https://{PUBLIC_IP}:443/abc?x=1"
        assert target.host_header == "short.example.gov.cn"
        assert target.sni_hostname == "short.example.gov.cn"

    def test_accepts_public(self) -> None:
        """公网地址放行。契约是「不合法才抛」，所以断言的是**它真的走到了 DNS 校验**。"""
        resolved: list[str] = []

        def _spy(host: str) -> list[str]:
            resolved.append(host)
            return [PUBLIC_IP]

        validate_outbound_url(_HOP, resolver=_spy)
        assert resolved, "公网地址应当真的去解析（说明校验走到了 DNS 那一步）"


# ───────────────────────── 纯函数 ─────────────────────────


class TestLinkExtraction:
    def test_finds_relative_href(self) -> None:
        html = '<a href="/files/a.pdf">下载</a>'
        assert _extract_document_links(html, base_url="https://x.example/p/1") == ["https://x.example/files/a.pdf"]

    def test_finds_data_src_and_iframe_src(self) -> None:
        html = '<div data-src="b.pdf"></div><iframe src="/c.pdf"></iframe>'
        found = _extract_document_links(html, base_url="https://x.example/p/1")
        assert "https://x.example/p/b.pdf" in found
        assert "https://x.example/c.pdf" in found

    def test_finds_bare_url_in_rendered_text(self) -> None:
        """草料这类页面把文件链接渲染成纯文本，`<a>` 里反而没有——这条必须支持。"""
        text = "文件地址：\nhttps://cdn.example.com/rsrc/a.pdf\n"
        assert _extract_document_links(text, base_url="https://x.example/p/1") == ["https://cdn.example.com/rsrc/a.pdf"]

    def test_trims_trailing_punctuation(self) -> None:
        text = "下载（https://cdn.example.com/a.pdf）。"
        assert _extract_document_links(text, base_url="https://x.example/") == ["https://cdn.example.com/a.pdf"]

    def test_ignores_non_documents_and_dedupes(self) -> None:
        html = '<a href="/a.html">x</a><a href="/a.pdf">a</a><img src="/a.pdf">'
        assert _extract_document_links(html, base_url="https://x.example/") == ["https://x.example/a.pdf"]


class TestFilename:
    def test_has_hash_prefix_and_pdf_suffix(self) -> None:
        name = _document_filename("https://cdn.example/a", PDF_BYTES)
        assert name.endswith(".pdf")
        assert len(name.split("_")[0]) == 8

    def test_same_name_different_content_never_collides(self) -> None:
        """同名不同内容必须并存：新一轮冻结的告知书不能替掉上一轮的。"""
        a = _document_filename("https://cdn.example/notice.pdf", b"%PDF-1.7 A")
        b = _document_filename("https://cdn.example/notice.pdf", b"%PDF-1.7 B")
        assert a != b

    def test_same_content_same_name(self) -> None:
        assert _document_filename("https://cdn.example/a.pdf", PDF_BYTES) == _document_filename(
            "https://cdn.example/a.pdf", PDF_BYTES
        )


class TestMasking:
    def test_drops_query_string(self) -> None:
        masked = _mask("https://qr61.cn/oqjGuJ/qKIUBcd?token=secret123")
        assert "secret123" not in masked
        assert "qr61.cn" in masked

    def test_invalid_url_is_safe(self) -> None:
        assert _mask("not a url") == "<invalid-url>"


# ───────────────────────── HTTP 主路径 ─────────────────────────


class TestHttpPath:
    def test_short_link_302_to_pdf(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/abc":
                return httpx.Response(302, headers={"location": "https://cdn.example/d/a.pdf"})
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

        resolver, storage = _resolver(handler)
        outcome = resolver.resolve([_HOP], sms_id=42)

        assert outcome.ok
        doc = outcome.documents[0]
        assert doc.via == "http"
        assert doc.size == len(PDF_BYTES)
        assert doc.final_url.endswith("/d/a.pdf")
        assert list(storage.saved) == [f"court_sms/entry/42/{doc.filename}"]

    def test_static_html_direct_link_does_not_need_browser(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/abc":
                return httpx.Response(
                    200, headers={"content-type": "text/html"}, content=b'<html><a href="/x.pdf">x</a></html>'
                )
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

        renderer_called: list[str] = []

        def renderer(url: str) -> _RenderedPage:
            renderer_called.append(url)
            return _RenderedPage(final_url=url, text="", html="", links=[])

        resolver, _ = _resolver(handler, renderer=renderer, allow_browser=True)
        outcome = resolver.resolve([_HOP], sms_id=1)

        assert outcome.ok
        assert outcome.documents[0].via == "http"
        assert renderer_called == []  # 静态页拿得到就不许起浏览器

    def test_pdf_detected_by_magic_when_content_type_missing(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=PDF_BYTES)

        resolver, _ = _resolver(handler)
        assert resolver.resolve([_HOP], sms_id=1).ok

    def test_http_error_is_reported_not_raised(self) -> None:
        resolver, _ = _resolver(lambda request: httpx.Response(404))
        outcome = resolver.resolve([_HOP], sms_id=1)

        assert outcome.ok is False
        assert "404" in outcome.reason
        assert outcome.trace  # 留证：每跳都记

    def test_redirect_to_private_ip_is_blocked(self) -> None:
        """经典打点：正常域名 302 到内网 / 云元数据。"""
        free_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            free_hosts.append(str(request.url))
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})

        resolver, _ = _resolver(handler)
        outcome = resolver.resolve([_HOP], sms_id=1)

        assert outcome.ok is False
        assert "内网" in outcome.reason
        # 只发出了第一跳，第二跳在发请求之前就被拦下
        assert len(free_hosts) == 1

    def test_requests_are_pinned_to_validated_ip_with_host_and_sni(self) -> None:
        """R2-01：实际请求必须钉在已校验 IP 上（Host/SNI 保留原域名），不再二次解析 DNS。"""
        seen: list[Any] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

        resolver, _ = _resolver(handler)
        assert resolver.resolve([_HOP], sms_id=1).ok

        assert seen, "应当发出请求"
        req = seen[0]
        assert req.url.host == PUBLIC_IP, "连接目标必须替换成已校验 IP（钉 IP）"
        assert req.headers["host"] == "short.example.gov.cn"
        assert req.extensions.get("sni_hostname") == "short.example.gov.cn"

    def test_dns_rebinding_after_validation_cannot_redirect_connection(self) -> None:
        """校验返回公网、随后 DNS 改成内网（rebinding）时，连接仍指向校验通过的那个 IP。"""
        answers = iter([[PUBLIC_IP], [PUBLIC_IP], ["127.0.0.1"], ["127.0.0.1"]])
        resolver_ips = lambda _host: next(answers, ["127.0.0.1"])  # noqa: E731
        seen_hosts: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_hosts.append(request.url.host)
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

        storage = _MemStorage()
        resolver = DocumentEntryResolver(
            client_factory=_client_factory(handler),
            host_resolver=resolver_ips,
            allow_browser=False,
            storage=storage,
        )
        outcome = resolver.resolve([_HOP], sms_id=3)

        assert outcome.ok, outcome.reason
        # 请求 URL 的主机是已校验 IP 而不是域名：httpx 不会再去解析 rebound 后的 127.0.0.1。
        assert seen_hosts == [PUBLIC_IP]

    def test_too_many_redirects(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"location": f"https://short.example.gov.cn/{request.url.path}x"})

        resolver, _ = _resolver(handler)
        outcome = resolver.resolve([_HOP], sms_id=1)

        assert outcome.ok is False
        assert "超过" in outcome.reason
        assert len(outcome.trace) >= MAX_HOPS

    def test_non_pdf_document_is_unsupported(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
                content=b"PK\x03\x04",
            )

        resolver, _ = _resolver(handler)
        outcome = resolver.resolve([_HOP], sms_id=1)

        assert outcome.ok is False
        assert "非 PDF" in outcome.reason

    def test_oversize_response_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.automation.services.sms.document_entry_resolver.MAX_BYTES", 10)

        resolver, _ = _resolver(lambda request: httpx.Response(200, content=PDF_BYTES))
        outcome = resolver.resolve([_HOP], sms_id=1)

        assert outcome.ok is False
        assert "20 MB" in outcome.reason


# ───────────────────────── Playwright 兜底 ─────────────────────────


class TestBrowserFallback:
    def _spa_handler(self) -> Any:
        """模拟草料：HTML 骨架里没有任何 pdf 字符串。"""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/abc":
                return httpx.Response(
                    200, headers={"content-type": "text/html"}, content=b"<!DOCTYPE html><div id=app></div>"
                )
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

        return handler

    def test_rendered_text_yields_document(self) -> None:
        pdf_url = "https://cdn.example/rsrc/a.pdf"

        def renderer(url: str) -> _RenderedPage:
            return _RenderedPage(final_url=url, text=f"文件地址：\n{pdf_url}\n", html="", links=[])

        resolver, storage = _resolver(self._spa_handler(), renderer=renderer, allow_browser=True)
        outcome = resolver.resolve([_HOP], sms_id=7)

        assert outcome.ok
        assert outcome.documents[0].via == "playwright"
        assert storage.saved

    def test_rendered_anchor_links_are_used(self) -> None:
        def renderer(url: str) -> _RenderedPage:
            return _RenderedPage(final_url=url, text="", html="", links=["https://cdn.example/b.pdf"])

        resolver, _ = _resolver(self._spa_handler(), renderer=renderer, allow_browser=True)
        assert resolver.resolve([_HOP], sms_id=7).ok

    def test_browser_disabled_reports_reason(self) -> None:
        resolver, _ = _resolver(self._spa_handler(), renderer=None, allow_browser=False)
        outcome = resolver.resolve([_HOP], sms_id=7)

        assert outcome.ok is False
        assert "COURT_SMS_ENTRY_BROWSER" in outcome.reason

    def test_render_failure_becomes_reason(self) -> None:
        def renderer(url: str) -> _RenderedPage:
            raise EntryResolutionError("Playwright 渲染失败：TimeoutError")

        resolver, _ = _resolver(self._spa_handler(), renderer=renderer, allow_browser=True)
        outcome = resolver.resolve([_HOP], sms_id=7)

        assert outcome.ok is False
        assert "渲染失败" in outcome.reason

    def test_rendered_page_without_links_reports_reason(self) -> None:
        def renderer(url: str) -> _RenderedPage:
            return _RenderedPage(final_url=url, text="该内容已被删除", html="", links=[])

        resolver, _ = _resolver(self._spa_handler(), renderer=renderer, allow_browser=True)
        outcome = resolver.resolve([_HOP], sms_id=7)

        assert outcome.ok is False
        assert "没有任何文书链接" in outcome.reason


# ───────────────────────── 多入口 ─────────────────────────


class TestMultipleEntries:
    def test_first_fails_second_succeeds(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/bad":
                return httpx.Response(500)
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=PDF_BYTES)

        resolver, _ = _resolver(handler)
        outcome = resolver.resolve(["https://short.example.gov.cn/bad", _HOP], sms_id=1)

        assert outcome.ok
        assert len(outcome.documents) == 1

    def test_entry_urls_are_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.automation.services.sms.document_entry_resolver.MAX_ENTRY_URLS", 1)
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            return httpx.Response(500)

        resolver, _ = _resolver(handler)
        resolver.resolve(
            [
                "https://short.example.gov.cn/a",
                "https://short.example.gov.cn/b",
                "https://short.example.gov.cn/c",
            ],
            sms_id=1,
        )
        assert seen == ["/a"]


class TestStoragePath:
    def test_file_path_is_under_media_root(self) -> None:
        resolver, _ = _resolver(lambda request: httpx.Response(200, content=PDF_BYTES))
        doc = resolver.resolve([_HOP], sms_id=9).documents[0]

        assert str(settings.MEDIA_ROOT) in doc.file_path
        assert "/court_sms/entry/9/" in doc.file_path
