"""共享出站安全下载层（apps.core.http.safe_outbound）回归测试。

钉住 B-INJ-07 / B-INJ-08 共用的四道约束：
1. 地址判定复用 ``outbound_guard``——私网/环回/链路本地（云元数据）/保留地址一律拒；
2. 可选域名白名单（精确 + ``*.`` 通配）叠加在公网校验之上；
3. 钉 IP：URL 主机换成已校验 IP，Host 头 / SNI 保留原域名（消除 DNS rebinding）；
4. 手动逐跳重定向（``follow_redirects=False``）、每跳重新校验、字节上限
   （Content-Length 预检 + 实读累计）与失败后清理半截文件。
"""

from __future__ import annotations

from typing import Any
from unittest import mock

import httpx
import pytest

from apps.core.http.safe_outbound import (
    OutboundPayloadTooLarge,
    OutboundTooManyRedirects,
    OutboundURLBlocked,
    download_bytes,
    download_to_path,
    parse_outbound_url,
    pinned_request_parts,
    validate_public_target,
)


def _patch_dns(mapping: dict[str, str]) -> Any:
    """把 outbound_guard 的 DNS 解析替换成按主机名查表的桩（未列出的主机返回公网 IP）。"""
    from apps.core.utils.outbound_guard import parse_ip

    def _fake_resolve_host_ips(host: str) -> list[Any]:
        addr = parse_ip(mapping.get(host, "93.184.216.34"))
        assert addr is not None
        return [addr]

    return mock.patch("apps.core.utils.outbound_guard.resolve_host_ips", side_effect=_fake_resolve_host_ips)


class TestParseOutboundUrl:
    def test_rejects_non_http_scheme(self) -> None:
        with pytest.raises(OutboundURLBlocked, match="仅允许"):
            parse_outbound_url("file:///etc/passwd", schemes=("https",))
        with pytest.raises(OutboundURLBlocked, match="仅允许"):
            parse_outbound_url("ftp://example.com/a", schemes=("http", "https"))

    def test_rejects_userinfo(self) -> None:
        with pytest.raises(OutboundURLBlocked, match="用户名/密码"):
            parse_outbound_url("https://user:pass@example.com/a", schemes=("https",))  # pragma: allowlist secret

    def test_rejects_missing_host(self) -> None:
        with pytest.raises(OutboundURLBlocked, match="缺少主机名"):
            parse_outbound_url("https:///a", schemes=("https",))

    def test_accepts_valid_https(self) -> None:
        parsed = parse_outbound_url("https://example.com/a?x=1", schemes=("https",))
        assert parsed.host == "example.com"
        assert parsed.scheme == "https"


class TestValidatePublicTarget:
    @pytest.mark.parametrize(
        "url",
        [
            "https://127.0.0.1/a",
            "https://10.0.0.5/a",
            "https://169.254.169.254/latest/meta-data/",
            "https://192.168.1.1/a",
            "https://[::1]/a",
            "https://[::ffff:0:a00:1]/a",
            "https://[64:ff9b::7f00:1]/a",
            "http://example.com/a",
            "https://user:pass@example.com/a",  # pragma: allowlist secret
        ],
    )
    def test_blocks_non_public_and_invalid_targets(self, url: str) -> None:
        with pytest.raises(OutboundURLBlocked):
            validate_public_target(url)

    def test_accepts_public_literal_ip(self) -> None:
        target = validate_public_target("https://93.184.216.34/a")
        assert target.pinned_ip == "93.184.216.34"
        assert target.host == "93.184.216.34"

    def test_domain_resolving_to_private_is_blocked(self) -> None:
        with _patch_dns({"evil.example.com": "10.0.0.5"}):
            with pytest.raises(OutboundURLBlocked, match="不是可出站公网地址"):
                validate_public_target("https://evil.example.com/a")

    def test_domain_with_mixed_public_and_private_blocked(self) -> None:
        from apps.core.utils.outbound_guard import parse_ip

        addrs = [parse_ip("93.184.216.34"), parse_ip("127.0.0.1")]
        with mock.patch("apps.core.utils.outbound_guard.resolve_host_ips", return_value=addrs):
            with pytest.raises(OutboundURLBlocked):
                validate_public_target("https://mixed.example.com/a")

    def test_dns_failure_fails_closed(self) -> None:
        with mock.patch("apps.core.utils.outbound_guard.resolve_host_ips", side_effect=OSError("dns down")):
            with pytest.raises(OutboundURLBlocked):
                validate_public_target("https://down.example.com/a")

    def test_exact_allowed_hosts_whitelist(self) -> None:
        with _patch_dns({}):
            assert validate_public_target("https://cdn.mineru.net/r.zip", allowed_hosts=("cdn.mineru.net",)).host == (
                "cdn.mineru.net"
            )
            with pytest.raises(OutboundURLBlocked, match="域名白名单"):
                validate_public_target("https://evil.example.com/r.zip", allowed_hosts=("cdn.mineru.net",))

    def test_wildcard_allowed_hosts(self) -> None:
        with _patch_dns({}):
            assert (
                validate_public_target("https://a.b.example-cdn.com/r.zip", allowed_hosts=("*.example-cdn.com",)).host
                == "a.b.example-cdn.com"
            )
            assert (
                validate_public_target("https://example-cdn.com/r.zip", allowed_hosts=("*.example-cdn.com",)).host
                == "example-cdn.com"
            )
            with pytest.raises(OutboundURLBlocked):
                validate_public_target("https://notexample-cdn.com/r.zip", allowed_hosts=("*.example-cdn.com",))

    def test_whitelist_does_not_bypass_private_ip_check(self) -> None:
        with _patch_dns({"cdn.mineru.net": "10.0.0.9"}):
            with pytest.raises(OutboundURLBlocked, match="不是可出站公网地址"):
                validate_public_target("https://cdn.mineru.net/r.zip", allowed_hosts=("cdn.mineru.net",))


class TestPinnedRequestParts:
    def test_https_keeps_host_header_and_sni(self) -> None:
        url = parse_outbound_url("https://example.com:8443/a?x=1", schemes=("https",))
        pinned, headers, extensions = pinned_request_parts(url, "93.184.216.34")
        assert pinned.host == "93.184.216.34"
        assert pinned.port == 8443
        assert pinned.path == "/a"
        assert headers["Host"] == "example.com:8443"
        assert extensions["sni_hostname"] == "example.com"

    def test_http_has_no_sni_extension(self) -> None:
        url = parse_outbound_url("http://127.0.0.1:9980/cache/x", schemes=("http",))
        pinned, headers, extensions = pinned_request_parts(url, "127.0.0.1")
        assert pinned.host == "127.0.0.1"
        assert headers["Host"] == "127.0.0.1:9980"
        assert "sni_hostname" not in extensions


def _mock_client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


class TestDownloadBytesAndRedirects:
    def test_download_bytes_pins_ip_and_returns_body(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, content=b"hello", headers={"content-type": "text/plain"})

        with _patch_dns({}), _mock_client(handler) as client:
            final_url, headers, body = download_bytes(
                client,
                "https://example.com/file",
                validate=lambda u: validate_public_target(u),
                max_bytes=1024,
            )

        assert body == b"hello"
        assert final_url == "https://example.com/file"
        assert headers.get("content-type") == "text/plain"
        assert len(seen) == 1
        assert seen[0].url.host == "93.184.216.34", "请求必须钉在已校验 IP 上"
        assert seen[0].headers["host"] == "example.com"
        assert seen[0].extensions["sni_hostname"] == "example.com"

    def test_redirect_to_private_is_blocked_and_not_followed(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            if len(seen) == 1:
                return httpx.Response(302, headers={"location": "https://evil.internal/secret"})
            return httpx.Response(200, content=b"leak")

        with _patch_dns({"evil.internal": "169.254.169.254"}), _mock_client(handler) as client:
            with pytest.raises(OutboundURLBlocked):
                download_bytes(
                    client,
                    "https://public.example.com/start",
                    validate=lambda u: validate_public_target(u),
                    max_bytes=1024,
                )

        assert len(seen) == 1, "重定向到内网时不得发出第二跳请求"

    def test_redirect_to_public_same_origin_relative_location_followed(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            if len(seen) == 1:
                return httpx.Response(302, headers={"location": "/final"})
            return httpx.Response(200, content=b"ok")

        with _patch_dns({}), _mock_client(handler) as client:
            _final, _headers, body = download_bytes(
                client,
                "https://example.com/start",
                validate=lambda u: validate_public_target(u),
                max_bytes=1024,
            )

        assert body == b"ok"
        assert len(seen) == 2
        assert seen[1].endswith("/final")

    def test_too_many_redirects(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"location": "/loop"})

        with _patch_dns({}), _mock_client(handler) as client:
            with pytest.raises(OutboundTooManyRedirects):
                download_bytes(
                    client,
                    "https://example.com/loop",
                    validate=lambda u: validate_public_target(u),
                    max_bytes=1024,
                    max_redirects=2,
                )

    def test_redirect_without_location_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302)

        with _patch_dns({}), _mock_client(handler) as client:
            with pytest.raises(OutboundURLBlocked, match="Location"):
                download_bytes(
                    client,
                    "https://example.com/x",
                    validate=lambda u: validate_public_target(u),
                    max_bytes=1024,
                )

    def test_declared_content_length_over_cap_rejected_before_reading(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x" * 10, headers={"content-length": "999999"})

        with _patch_dns({}), _mock_client(handler) as client:
            with pytest.raises(OutboundPayloadTooLarge, match="Content-Length"):
                download_bytes(
                    client,
                    "https://example.com/big",
                    validate=lambda u: validate_public_target(u),
                    max_bytes=100,
                )

    def test_streamed_body_over_cap_without_length_header_aborts(self) -> None:
        class _Chunked(httpx.SyncByteStream):
            def __iter__(self) -> Any:
                yield b"a" * 60
                yield b"b" * 60

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=_Chunked())

        with _patch_dns({}), _mock_client(handler) as client:
            with pytest.raises(OutboundPayloadTooLarge, match="响应体超过上限"):
                download_bytes(
                    client,
                    "https://example.com/big",
                    validate=lambda u: validate_public_target(u),
                    max_bytes=100,
                    chunk_size=128,
                )

    def test_http_error_status_raises(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, content=b"nope")

        with _patch_dns({}), _mock_client(handler) as client:
            with pytest.raises(httpx.HTTPStatusError):
                download_bytes(
                    client,
                    "https://example.com/missing",
                    validate=lambda u: validate_public_target(u),
                    max_bytes=1024,
                )


class TestDownloadToPath:
    def test_downloads_to_file(self, tmp_path: Any) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"payload")

        dest = tmp_path / "out.bin"
        with _patch_dns({}), _mock_client(handler) as client:
            final_url = download_to_path(
                client,
                "https://example.com/file",
                dest,
                validate=lambda u: validate_public_target(u),
                max_bytes=1024,
            )

        assert final_url == "https://example.com/file"
        assert dest.read_bytes() == b"payload"

    def test_over_cap_removes_partial_file(self, tmp_path: Any) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x" * 500)

        dest = tmp_path / "out.bin"
        with _patch_dns({}), _mock_client(handler) as client:
            with pytest.raises(OutboundPayloadTooLarge):
                download_to_path(
                    client,
                    "https://example.com/file",
                    dest,
                    validate=lambda u: validate_public_target(u),
                    max_bytes=100,
                )

        assert not dest.exists(), "超限中止后不得留下半截文件"

    def test_blocked_target_never_requests(self, tmp_path: Any) -> None:
        called = False

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, content=b"should-not-happen")

        dest = tmp_path / "out.bin"
        with _mock_client(handler) as client:
            with pytest.raises(OutboundURLBlocked):
                download_to_path(
                    client,
                    "https://127.0.0.1/secret",
                    dest,
                    validate=lambda u: validate_public_target(u),
                    max_bytes=1024,
                )

        assert called is False
        assert not dest.exists()
