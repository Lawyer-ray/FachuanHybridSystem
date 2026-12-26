"""Coverage tests for reminders/services/calendar_providers/__init__.py and ics_url_provider.py."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


class TestCalendarProvidersInit:
    def test_get_provider_ics(self) -> None:
        from apps.reminders.services.calendar_providers import get_provider

        provider = get_provider("ics")
        assert provider is not None

    def test_get_provider_ics_url(self) -> None:
        from apps.reminders.services.calendar_providers import get_provider

        provider = get_provider("ics_url")
        assert provider is not None

    def test_get_provider_unknown(self) -> None:
        from apps.reminders.services.calendar_providers import get_provider

        with pytest.raises(KeyError, match="Unknown provider"):
            get_provider("nonexistent_provider")

    def test_get_available_providers(self) -> None:
        from apps.reminders.services.calendar_providers import get_available_providers

        result = get_available_providers()
        assert isinstance(result, list)
        names = [p["name"] for p in result]
        assert "ics" in names
        assert "ics_url" in names

    def test_all_exports(self) -> None:
        from apps.reminders.services.calendar_providers import (
            CalendarEvent,
            CalendarEventProvider,
            IcsFileProvider,
            IcsUrlProvider,
            get_available_providers,
            get_provider,
            provider_available,
        )

        assert CalendarEvent is not None
        assert CalendarEventProvider is not None


class TestIcsUrlProviderValidateUrl:
    def setup_method(self) -> None:
        from apps.reminders.services.calendar_providers.ics_url_provider import IcsUrlProvider

        self.provider = IcsUrlProvider()

    def test_valid_https_url(self) -> None:
        # 不依赖本机 DNS：代理 fake-ip / 内网 DNS 会把 example.com 解析到 198.18.x 这类保留段，
        # 真实的 SSRF 校验会据此拒绝——那是环境问题，不是 URL 不合法。这里钉住「公网域名放行」。
        import socket as _socket

        public_ip = [(_socket.AF_INET, _socket.SOCK_STREAM, _socket.IPPROTO_TCP, "", ("93.184.216.34", 0))]
        with patch(
            "apps.reminders.services.calendar_providers.ics_url_provider.socket.getaddrinfo",
            return_value=public_ip,
        ):
            assert self.provider._validate_url("https://example.com/calendar.ics") == ""

    def test_rejects_http(self) -> None:
        assert "https" in self.provider._validate_url("http://example.com/calendar.ics")

    def test_rejects_no_hostname(self) -> None:
        assert "主机名" in self.provider._validate_url("https://")

    def test_rejects_localhost(self) -> None:
        assert "本地" in self.provider._validate_url("https://localhost/ics")

    def test_rejects_loopback_ip(self) -> None:
        assert "内网" in self.provider._validate_url("https://127.0.0.1/ics")

    def test_rejects_private_ip(self) -> None:
        assert "内网" in self.provider._validate_url("https://192.168.1.1/ics")

    def test_rejects_reserved_ip(self) -> None:
        assert "内网" in self.provider._validate_url("https://0.0.0.0/ics")

    def test_rejects_ipv6_loopback(self) -> None:
        # S36-06（2026-11-23 二轮审计）：原断言只校验 isinstance(result, str)，
        # _validate_url 放行（返回 ""）时同样成立 → 零回归保护；
        # 现在直接断言「内网地址」拦截口径。urlparse 会去掉方括号，
        # hostname 拿到 "::1"，走 ipaddress 字面量分支而非域名分支。
        assert "内网" in self.provider._validate_url("https://[::1]/ics")

    def test_rejects_ipv6_expanded_loopback(self) -> None:
        # 全展开写法与 [::1] 等价，同样必须走字面量 IP 判定
        assert "内网" in self.provider._validate_url("https://[0:0:0:0:0:0:0:1]/ics")

    def test_rejects_ipv4_mapped_ipv6_loopback(self) -> None:
        # IPv4-mapped 写法可绕过只看 IPv4 字面量的实现
        assert "内网" in self.provider._validate_url("https://[::ffff:127.0.0.1]/ics")

    def test_invalid_url_format(self) -> None:
        result = self.provider._validate_url("not a url at all")
        assert "无效" in result or "协议" in result

    def test_rejects_0_0_0_0(self) -> None:
        assert "内网" in self.provider._validate_url("https://0.0.0.0/ics")

    @pytest.mark.parametrize(
        "url",
        [
            # 2026-12-26 安全专项 B-INJ-06 同族缺口：fetch_url 补口时一并覆盖 ICS provider。
            # 这些地址在 Python ipaddress 里 is_private/is_reserved 为 False 或旧口径漏拦，
            # LibreChat GHSA-j9fg-f7w5-xf6r 同款 IPv4-translated 与 NAT64 均须拒。
            "https://[::ffff:0:a00:1]/ics",
            "https://[::ffff:0:7f00:1]/ics",
            "https://[::ffff:10.0.0.1]/ics",
            "https://[64:ff9b::7f00:1]/ics",
            "https://[64:ff9b:1::7f00:1]/ics",
            "https://224.0.0.1/ics",
            "https://198.18.0.134/ics",
            "https://240.0.0.1/ics",
            "https://100.64.0.1/ics",
            "https://192.0.0.1/ics",
            "https://[ff02::1]/ics",
        ],
    )
    def test_rejects_non_public_alias_ranges(self, url: str) -> None:
        assert "内网" in self.provider._validate_url(url)

    def test_rejects_hostname_resolving_to_non_public_alias_ranges(self) -> None:
        import socket as _socket

        for bad in ("::ffff:0:a00:1", "64:ff9b::7f00:1", "224.0.0.1", "198.18.0.134"):
            infos = [(_socket.AF_INET6, _socket.SOCK_STREAM, _socket.IPPROTO_TCP, "", (bad, 0, 0, 0))]
            with patch(
                "apps.reminders.services.calendar_providers.ics_url_provider.socket.getaddrinfo",
                return_value=infos,
            ):
                assert "内网" in self.provider._validate_url("https://alias.example.com/ics"), bad
