"""出站 SSRF 守卫（apps.core.utils.outbound_guard）回归测试。

钉住 2026-12-26 安全专项 B-INJ-06 / D-BENCHMARK §2.7 的两类缺口：
1. 网段黑名单：IPv4-translated（::ffff:0:a00:1）、NAT64（64:ff9b::/96）、
   组播、198.18/15、保留段等非公网地址必须被拒；
2. DNS rebinding：域名解析结果逐个校验，返回可钉在连接上的已校验 IP，
   调用方不再二次解析。
"""

from __future__ import annotations

from unittest import mock

import pytest

from apps.core.utils.outbound_guard import (
    is_public_ip,
    parse_ip,
    resolve_host_ips,
    resolve_validated_ip,
    select_pinned_ip,
)


class TestParseIp:
    def test_strips_brackets_and_zone(self) -> None:
        assert str(parse_ip("[::1]")) == "::1"
        assert str(parse_ip("fe80::1%eth0")) == "fe80::1"

    def test_non_ip_returns_none(self) -> None:
        assert parse_ip("example.com") is None
        assert parse_ip("") is None


class TestIsPublicIp:
    @pytest.mark.parametrize(
        "ip",
        [
            # IPv4 私有 / 环回 / 链路本地 / 保留 / 组播
            "127.0.0.1",
            "10.0.0.1",
            "172.16.0.1",
            "192.168.1.1",
            "169.254.169.254",
            "100.64.0.1",
            "0.0.0.0",
            "224.0.0.1",
            "239.1.2.3",
            "240.0.0.1",
            "255.255.255.255",
            "198.18.0.134",
            "192.0.0.1",
            "192.88.99.1",
            "192.0.2.1",
            "198.51.100.1",
            "203.0.113.1",
            # IPv6 私有 / 环回 / 过渡前缀 / NAT64 / 组播
            "::",
            "::1",
            "::ffff:127.0.0.1",
            "::ffff:0:a00:1",
            "::ffff:0:7f00:1",
            "64:ff9b::7f00:1",
            "64:ff9b:1::7f00:1",
            "2002:0a01:0203::",
            "2001:0:c0a8:101::",
            "fe80::1",
            "fc00::1",
            "ff02::1",
            "fec0::1",
            "2001:db8::1",
            "2001:20::1",
            "100::1",
            "3fff::1",
        ],
    )
    def test_rejects_non_public(self, ip: str) -> None:
        assert is_public_ip(ip) is False

    @pytest.mark.parametrize(
        "ip",
        ["93.184.216.34", "8.8.8.8", "1.1.1.1", "2606:4700::1111", "2001:4860:4860::8888"],
    )
    def test_accepts_public(self, ip: str) -> None:
        assert is_public_ip(ip) is True

    def test_garbage_is_not_public(self) -> None:
        assert is_public_ip("not-an-ip") is False


class TestResolveHostIps:
    def test_dedupes_addresses(self) -> None:
        infos = [
            (None, None, None, "", ("93.184.216.34", 0)),
            (None, None, None, "", ("93.184.216.34", 0)),
            (None, None, None, "", ("2606:4700::1111", 0)),
        ]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            addresses = resolve_host_ips("example.com")
        assert [str(a) for a in addresses] == ["93.184.216.34", "2606:4700::1111"]

    def test_select_pinned_prefers_ipv4(self) -> None:
        v6 = parse_ip("2606:4700::1111")
        v4 = parse_ip("93.184.216.34")
        assert v6 is not None and v4 is not None
        assert str(select_pinned_ip([v6, v4])) == "93.184.216.34"
        assert str(select_pinned_ip([v6])) == "2606:4700::1111"


class TestResolveValidatedIp:
    def test_literal_public(self) -> None:
        assert resolve_validated_ip("93.184.216.34") == "93.184.216.34"
        assert resolve_validated_ip("2606:4700::1111") == "2606:4700::1111"

    @pytest.mark.parametrize("host", ["::ffff:0:a00:1", "64:ff9b::7f00:1", "224.0.0.1", "198.18.0.134"])
    def test_literal_non_public_rejected(self, host: str) -> None:
        assert resolve_validated_ip(host) is None

    def test_domain_returns_pinned_public_ip(self) -> None:
        infos = [
            (None, None, None, "", ("2606:4700::1111", 0)),
            (None, None, None, "", ("93.184.216.34", 0)),
        ]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            assert resolve_validated_ip("example.com") == "93.184.216.34"

    def test_domain_with_any_non_public_address_rejected(self) -> None:
        infos = [
            (None, None, None, "", ("93.184.216.34", 0)),
            (None, None, None, "", ("127.0.0.1", 0)),
        ]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            assert resolve_validated_ip("mixed.example.com") is None

    def test_domain_rebound_to_alias_range_rejected(self) -> None:
        for bad in ("::ffff:0:a00:1", "64:ff9b::7f00:1", "224.0.0.1", "198.18.0.134"):
            infos = [(None, None, None, "", (bad, 0))]
            with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
                assert resolve_validated_ip("alias.example.com") is None, bad

    def test_dns_failure_fails_closed(self) -> None:
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", side_effect=OSError("dns down")):
            assert resolve_validated_ip("nonexistent.invalid") is None

    def test_empty_result_fails_closed(self) -> None:
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=[]):
            assert resolve_validated_ip("empty.example.com") is None

    def test_empty_host_rejected(self) -> None:
        assert resolve_validated_ip("") is None


class TestValidatePort:
    @pytest.mark.parametrize("port", [0, -1, 65536, True, "443"])
    def test_rejects_invalid_ports(self, port: object) -> None:
        from apps.core.utils.outbound_guard import OutboundTargetError, validate_port

        with pytest.raises(OutboundTargetError):
            validate_port(port)  # type: ignore[arg-type]

    def test_port_whitelist_enforced(self) -> None:
        from apps.core.utils.outbound_guard import ALLOWED_HTTPS_PORTS, OutboundTargetError, validate_port

        assert validate_port(443, allowed_ports=ALLOWED_HTTPS_PORTS) == 443
        with pytest.raises(OutboundTargetError, match="不允许的端口"):
            validate_port(8443, allowed_ports=ALLOWED_HTTPS_PORTS)


class TestValidateOutboundHost:
    def test_public_host_returns_pinned_ip(self) -> None:
        from apps.core.utils.outbound_guard import validate_outbound_host

        infos = [(None, None, None, "", ("93.184.216.34", 0))]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            assert validate_outbound_host("example.com", port=443, allowed_ports=frozenset({443})) == "93.184.216.34"

    @pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "example.com/bad", "a@b"])
    def test_rejects_bad_hosts(self, host: str) -> None:
        from apps.core.utils.outbound_guard import OutboundTargetError, validate_outbound_host

        infos = [(None, None, None, "", ("93.184.216.34", 0))]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            with pytest.raises(OutboundTargetError):
                validate_outbound_host(host)


class TestValidateOutboundUrl:
    def test_public_https_pinned_parts(self) -> None:
        from apps.core.utils.outbound_guard import ALLOWED_HTTPS_PORTS, validate_outbound_url

        infos = [(None, None, None, "", ("93.184.216.34", 0))]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            target = validate_outbound_url(
                "https://api.example.com:443/v1/x?a=1", schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS
            )
        assert target.host == "api.example.com"
        assert target.port == 443
        assert target.pinned_ip == "93.184.216.34"
        assert target.pinned_url == "https://93.184.216.34:443/v1/x?a=1"
        assert target.host_header == "api.example.com"
        assert target.sni_hostname == "api.example.com"

    def test_non_default_explicit_port_kept_in_host_header(self) -> None:
        from apps.core.utils.outbound_guard import validate_outbound_url

        infos = [(None, None, None, "", ("93.184.216.34", 0))]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            target = validate_outbound_url("https://api.example.com:8443/v1", schemes=("https",))
        assert target.host_header == "api.example.com:8443"
        assert target.pinned_url == "https://93.184.216.34:8443/v1"

    def test_ipv6_public_pinned_url_bracketed(self) -> None:
        from apps.core.utils.outbound_guard import validate_outbound_url

        target = validate_outbound_url("https://[2606:4700::1111]/x", schemes=("https",))
        assert target.pinned_ip == "2606:4700::1111"
        assert target.pinned_url == "https://[2606:4700::1111]:443/x"
        assert target.host_header == "[2606:4700::1111]"

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "ftp://example.com/x",
            "https://user:pass@example.com/x",  # pragma: allowlist secret
            "https://127.0.0.1/x",
            "https://[::1]/x",
            "https://example.com:8443/x",
            "https://example.com/ bad",
            "https:///nohost",
            "https://example.com:99999/x",
        ],
    )
    def test_rejects_unsafe_urls(self, url: str) -> None:
        from apps.core.utils.outbound_guard import ALLOWED_HTTPS_PORTS, OutboundTargetError, validate_outbound_url

        infos = [(None, None, None, "", ("93.184.216.34", 0))]
        with mock.patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=infos):
            with pytest.raises(OutboundTargetError):
                validate_outbound_url(url, schemes=("https",), allowed_ports=ALLOWED_HTTPS_PORTS)
