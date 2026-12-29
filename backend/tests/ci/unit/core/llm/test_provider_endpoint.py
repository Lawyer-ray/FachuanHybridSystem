"""``apps.core.llm.provider_endpoint``：本机/内网免鉴权平台判定。

守的是「什么时候可以把空 Key 当合法配置」这条边界：

- 本机/私网/link-local/CGNAT(100.64/10)/.local/localhost → 放行；
- 公网主机名 / 公网 IP / 非法 URL → 拒绝（漏填 Key 的云端平台必须报不可用，不能静默发匿名请求）。
"""

from __future__ import annotations

import pytest

from apps.core.llm.provider_endpoint import (
    KEYLESS_API_KEY,
    api_key_is_placeholder,
    is_keyless_provider,
    is_local_or_private_url,
)


class TestIsLocalOrPrivateUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1:11434/v1",
            "http://localhost:11434/v1",
            "http://[::1]:11434/v1",
            "http://192.168.1.20:8000/v1",
            "http://10.0.0.5/v1",
            "http://172.16.0.1/v1",
            "http://100.64.0.1/v1",
            "http://169.254.1.1/v1",
            "http://my-server.local:8080/v1",
            "https://ollama.lan.local/v1",
        ],
    )
    def test_local_or_private_hosts_allowed(self, url: str) -> None:
        assert is_local_or_private_url(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            "https://api.example.com/v1",
            "http://152.16.10.110:4000/v1",
            "https://api.openai.com/v1",
            "http://8.8.8.8/v1",
            "http://192.0.2.10:8000/v1",
            "",
            "   ",
            "not a url",
            "ftp://127.0.0.1/v1",
        ],
    )
    def test_public_or_invalid_urls_rejected(self, url: str) -> None:
        assert is_local_or_private_url(url) is False


class TestKeylessProvider:
    def test_empty_keys_on_local_url_is_keyless(self) -> None:
        assert is_keyless_provider("http://127.0.0.1:11434/v1", []) is True
        assert is_keyless_provider("http://192.168.1.5:8080/v1", ()) is True

    def test_empty_keys_on_public_url_is_not_keyless(self) -> None:
        assert is_keyless_provider("https://api.example.com/v1", []) is False

    def test_any_key_disables_keyless_even_locally(self) -> None:
        assert is_keyless_provider("http://127.0.0.1:11434/v1", ["sk-1"]) is False


class TestPlaceholderKey:
    def test_empty_and_constant_are_placeholder(self) -> None:
        assert api_key_is_placeholder("") is True
        assert api_key_is_placeholder("   ") is True
        assert api_key_is_placeholder(KEYLESS_API_KEY) is True

    def test_real_key_is_not_placeholder(self) -> None:
        assert api_key_is_placeholder("sk-real-key") is False
