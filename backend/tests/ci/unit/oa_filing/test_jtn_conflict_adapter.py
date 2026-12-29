"""JTNAdapter 的 ConflictQueryAdapter 三个薄委托方法单测（无网络、无浏览器、不建库）。

钉住三件事：
- ``conflict_name_variants`` → jtn 利冲 HTTP 客户端的 ``name_variants``；
- ``load_conflict_cookies(credential)`` → ``load_jtn_cookies(str(credential.account))``；
- ``build_conflict_client(cookies)`` → ``JtnConflictClient(cookies)``；
- ``cookie_file_path`` 与 ``jtn/auth/constants.py:cookie_path`` 是同一实现（同一结果）。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from apps.oa_filing.services.oa_scripts.jtn.adapter import JTNAdapter
from apps.oa_filing.services.oa_scripts.jtn.auth.constants import cookie_path
from apps.oa_filing.services.oa_scripts.jtn.conflict_check import http_client as jtn_http_client

_HTTP_CLIENT_MODULE = "apps.oa_filing.services.oa_scripts.jtn.conflict_check.http_client"


class TestConflictQueryAdapterDelegation:
    def test_conflict_name_variants_delegates_to_name_variants(self) -> None:
        adapter = JTNAdapter("acc", "p")
        with patch(f"{_HTTP_CLIENT_MODULE}.name_variants", return_value=["甲", " 甲 "]) as name_variants:
            result = adapter.conflict_name_variants(" 甲 ")

        name_variants.assert_called_once_with(" 甲 ")
        assert result == ["甲", " 甲 "]

    def test_load_conflict_cookies_delegates_with_account_string(self) -> None:
        adapter = JTNAdapter("acc", "p")
        credential = SimpleNamespace(account="user@example.test", password="p")
        with patch(f"{_HTTP_CLIENT_MODULE}.load_jtn_cookies", return_value={"ASP.NET_SessionId": "s1"}) as loader:
            result = adapter.load_conflict_cookies(credential)

        loader.assert_called_once_with("user@example.test")
        assert result == {"ASP.NET_SessionId": "s1"}

    def test_build_conflict_client_constructs_jtn_conflict_client(self) -> None:
        adapter = JTNAdapter("acc", "p")
        fake_client = MagicMock()
        with patch(f"{_HTTP_CLIENT_MODULE}.JtnConflictClient", return_value=fake_client) as client_cls:
            result = adapter.build_conflict_client({"ASP.NET_SessionId": "s1"})

        client_cls.assert_called_once_with({"ASP.NET_SessionId": "s1"})
        assert result is fake_client


class TestCookiePathSingleImplementation:
    def test_http_client_cookie_file_path_matches_auth_constants(self) -> None:
        for account in ("zhangsan", "user@example.test", "", "张律师"):
            assert jtn_http_client.cookie_file_path(account) == cookie_path(account)
